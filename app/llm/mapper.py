"""Unmapped constraint mapper operating within the per-update CallBudget."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from app.core.constraints import Constraint
from app.llm.client import CallBudget, CallObserver, LLMProvider, call_with_retry

logger = logging.getLogger(__name__)

CONSTRAINT_SCHEMA: dict[str, Any] = {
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
}

MAPPING_PROMPT = """Convert this operational constraint into a generic constraint type.

Constraint types:
- limit: maximum value (e.g., "vehicle can carry max 5000 kg")
- require: mandatory condition (e.g., "must use generator van for vaccines")
- forbid: prohibited action (e.g., "trucks cannot cross Dhok Bridge")
- priority: ordering preference (e.g., "prioritize School camp")
- time_window: temporal restriction (e.g., "deliver before 5 PM")

Area: {area}
Constraint text: "{text}"

Return JSON:
{{
  "type": "limit|require|forbid|priority|time_window",
  "subject": "...",
  "value": "...",
  "scope": null
}}
"""


@dataclass
class UnmappedConstraint:
    """Constraint text that the initial reader call could not classify."""

    area: str
    text: str
    attempts: int = 0


def log_unenforced(uc: UnmappedConstraint) -> None:
    """Log constraints that could not be mapped within the call budget."""
    logger.warning("UNENFORCED constraint | Area: %s | Text: %s", uc.area, uc.text)


def try_map(
    uc: UnmappedConstraint,
    provider: LLMProvider,
    budget: CallBudget,
    observe: CallObserver | None = None,
) -> Constraint | None:
    """Attempt to map one unmapped constraint; return None if budget is exhausted."""
    if budget.remaining_calls == 0:
        log_unenforced(uc)
        return None

    prompt = MAPPING_PROMPT.format(area=uc.area, text=uc.text)
    try:
        result = call_with_retry(provider, prompt, CONSTRAINT_SCHEMA, budget, max_retries=0, observe=observe)
        return Constraint(
            type=result["type"],
            subject=result["subject"],
            value=result["value"],
            scope=result.get("scope"),
            source_msg_id=None,
        )
    except Exception as exc:
        logger.warning("Failed to map constraint: %s | Error: %s", uc.text, exc)
        log_unenforced(uc)
        return None
