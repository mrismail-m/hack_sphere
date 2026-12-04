"""LLM-based message extraction and fuzzy number coverage verification."""

from __future__ import annotations

import json
import re
from typing import Any

from app.validation.schema import FACT_KEYS, ReaderOutput

READER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "schema_version": {"type": "string", "const": "1.0"},
        "messages": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "sender": {"type": "string"},
                    "sender_category": {
                        "type": "string",
                        "enum": [
                            "official",
                            "ngo",
                            "finance",
                            "donor",
                            "supplier",
                            "transport",
                            "driver",
                            "medical",
                            "volunteer",
                            "village",
                            "media",
                            "unknown",
                        ],
                    },
                    "date": {"type": "string"},
                    "effective_from": {"type": ["string", "null"]},
                    "kind": {
                        "type": "string",
                        "enum": ["fact", "rule", "instruction", "irrelevant"],
                    },
                    "affected_areas": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": ["shelter", "food", "transport", "medical", "budget", "shifts"],
                        },
                    },
                    "facts": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "key": {"type": "string"},
                                "subject": {"type": "string"},
                                "value": {},
                                "unit": {"type": ["string", "null"]},
                            },
                            "required": ["key", "subject", "value"],
                        },
                    },
                    "constraints": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "type": {
                                    "type": "string",
                                    "enum": ["limit", "require", "forbid", "priority", "time_window"],
                                },
                                "subject": {"type": "string"},
                                "value": {},
                                "scope": {"type": ["string", "null"]},
                            },
                            "required": ["type", "subject", "value"],
                        },
                    },
                    "unmapped": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "area": {"type": "string"},
                                "text": {"type": "string"},
                            },
                            "required": ["area", "text"],
                        },
                    },
                    "supersedes": {"type": "boolean"},
                },
                "required": ["id", "sender", "sender_category", "kind", "affected_areas"],
            },
        },
    },
    "required": ["schema_version", "messages"],
}

# Invented examples only — never reference sample pack values.
_INVENTED_EXAMPLES = """
Input: "1 | Municipal Office | 03 Oct | Tent City holds 120 people. 40 families registered."
Output fact keys: camp_capacity (subject="Tent City", value=120), family_count (subject="registered", value=40)

Input: "2 | Grain Vendor | 05 Oct | Naya rate Rs 150 per kg hai. Purana rate khatam."
Output: supersedes=true, facts=[{"key": "rate", "subject": "ration", "value": 150, "unit": "Rs/kg"}]
""".strip()

READING_PROMPT = """You are extracting structured data from operational messages for a flood relief planning system.

Messages are in English or Roman Urdu. Extract:
1. Sender category (official, ngo, finance, donor, supplier, transport, driver, medical, volunteer, village, media, unknown)
2. Facts (use only these keys: {fact_keys})
3. Constraints (types: limit, require, forbid, priority, time_window)
4. Affected areas (shelter, food, transport, medical, budget, shifts)

IMPORTANT:
- Camp names, vehicle names, fund names come ONLY from the messages
- Extract all numbers with their units
- If a constraint cannot be mapped to generic types, put it in "unmapped"
- Mark messages as "irrelevant" if they contain no actionable information
- Return ONLY valid JSON matching the schema below

Examples:
{examples}

Now extract from these messages:

{message_pack}

Return JSON conforming to this schema:
{schema}
"""


def create_reading_prompt(message_pack: str) -> str:
    """Build the reading prompt from sanitized message text."""
    return READING_PROMPT.format(
        fact_keys=", ".join(FACT_KEYS),
        examples=_INVENTED_EXAMPLES,
        message_pack=message_pack,
        schema=json.dumps(READER_SCHEMA, indent=2),
    )


def migration_layer(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize older or missing schema_version payloads to 1.0."""
    data = dict(raw)
    version = data.get("schema_version")
    if version is None or version != "1.0":
        data["schema_version"] = "1.0"
    if "messages" not in data or not isinstance(data["messages"], list):
        data["messages"] = []
    return data


def parse_reader_output(raw: dict[str, Any]) -> ReaderOutput:
    """Validate and parse raw LLM JSON into a ReaderOutput model."""
    migrated = migration_layer(raw)
    return ReaderOutput.model_validate(migrated)


def extract_numbers(text: str) -> list[str]:
    """Extract number-like tokens (plain, comma-separated, decimals, Rs, lakh)."""
    pattern = r"(?:Rs\.?\s*\d[\d,]*(?:\.\d+)?(?:\s*lakh)?|\d[\d,]*(?:\.\d+)?\s*lakh|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+|\d+)"
    return re.findall(pattern, text, flags=re.IGNORECASE)


def normalize_number(token: str) -> float:
    """Normalize a number string ('10,000' -> 10000.0, 'Rs 2.5 lakh' -> 250000.0)."""
    cleaned = re.sub(r"Rs\.?|PKR", "", token, flags=re.IGNORECASE).strip()
    is_lakh = "lakh" in cleaned.lower()
    cleaned = cleaned.replace(",", "")
    match = re.search(r"\d+(?:\.\d+)?", cleaned)
    if not match:
        return float("nan")
    val = float(match.group())
    return val * 100_000.0 if is_lakh else val


def coverage_check(message_pack: str, reader_output: dict[str, Any]) -> tuple[bool, list[str]]:
    """Verify every numeric token in message_pack appears in reader_output."""
    input_numbers = extract_numbers(message_pack)
    output_numbers = extract_numbers(json.dumps(reader_output))
    normalized_output = [normalize_number(n) for n in output_numbers]

    missing: list[str] = []
    for num in input_numbers:
        target = normalize_number(num)
        if not any(out_val == target for out_val in normalized_output):
            missing.append(num)

    return len(missing) == 0, missing
