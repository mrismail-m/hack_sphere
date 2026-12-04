"""Pydantic validation schemas, input sanitization, and core plan data models."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationInfo, field_validator

from app.core.constraints import AUTHORITY_LEVELS


class SecurityError(Exception):
    """Raised when input or LLM output fails security checks."""


FACT_KEYS: list[str] = [
    "camp_capacity",
    "family_count",
    "people_per_family",
    "ration_kg_day",
    "rate",
    "fund",
    "release_date",
    "vehicle",
    "volunteer_count",
    "hours",
    "route.allowed_vehicles",
    "road.closed",
    "medicine.cold_chain",
    "operation_start",
    "operation_days",
    "women_children_ratio",
    "bedding_kit_cost",
    "medicine_pack_cost",
    "camp_open",
    "camp_close",
    "shift_hours",
    "volunteers_per_shift",
    "doctor_cutoff",
    "doctor_max_hours",
    "vehicle.load",
]

RANGE_LIMITS: dict[str, tuple[float, float]] = {
    "family_count": (1, 10_000),
    "people_per_family": (1, 20),
    "ration_kg_day": (0.1, 100.0),
    "fund_amount": (0, 100_000_000),
    "fund": (0, 100_000_000),
    "vehicle_capacity": (100, 50_000),
    "volunteer_hours": (1, 16),
    "hours": (1, 16),
    "camp_capacity": (10, 5_000),
}

FORBIDDEN_PATTERNS: list[str] = [
    r"<script",
    r"javascript:",
    r"DROP\s+TABLE",
    r"rm\s+-rf",
    r"\x00",
]


def sanitize_input(text: str) -> str:
    """Validate length/security patterns and normalize Unicode + whitespace."""
    if len(text) > 50_000:
        raise ValueError("Message too long (max 50k chars)")

    for pattern in FORBIDDEN_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            raise SecurityError(f"Suspicious content detected: {pattern}")

    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"[\u200b-\u200f\u202a-\u202e\ufeff]", "", text)
    return "\n".join(" ".join(line.split()) for line in text.splitlines())


class Fact(BaseModel):
    """Validated operational fact extracted from a message."""

    key: str
    subject: str
    value: Any
    unit: str | None = None
    release_date: str | None = None

    @field_validator("key")
    @classmethod
    def key_must_be_known(cls, v: str) -> str:
        if v not in FACT_KEYS:
            raise ValueError(f"Unknown fact key: {v}")
        return v

    @field_validator("value")
    @classmethod
    def value_must_be_in_range(cls, v: Any, info: ValidationInfo) -> Any:
        key = info.data.get("key")
        if key in RANGE_LIMITS and isinstance(v, (int, float)) and not isinstance(v, bool):
            min_val, max_val = RANGE_LIMITS[key]
            if not (min_val <= v <= max_val):
                raise ValueError(
                    f"{key}={v} outside realistic range [{min_val}, {max_val}]"
                )
        return v


class ConstraintSchema(BaseModel):
    """Validated constraint extracted from a message."""

    type: Literal["limit", "require", "forbid", "priority", "time_window"]
    subject: str
    value: Any
    scope: str | None = None
    source_msg_id: int | None = None


class Message(BaseModel):
    """Structured representation of a single operational message."""

    id: int
    sender: str
    sender_category: str = "unknown"
    date: str = ""
    effective_from: str | None = None
    kind: Literal["fact", "rule", "instruction", "irrelevant"]
    affected_areas: list[str] = Field(default_factory=list)
    facts: list[Fact] = Field(default_factory=list)
    constraints: list[ConstraintSchema] = Field(default_factory=list)
    unmapped: list[dict[str, str]] = Field(default_factory=list)
    supersedes: bool = False

    @field_validator("sender_category")
    @classmethod
    def category_must_be_known(cls, v: str) -> str:
        normalized = v.strip().lower()
        if normalized not in AUTHORITY_LEVELS:
            return "unknown"
        return normalized


class ReaderOutput(BaseModel):
    """Top-level schema returned by the LLM Reader."""

    schema_version: str = "1.0"
    messages: list[Message] = Field(default_factory=list)

    @field_validator("schema_version")
    @classmethod
    def version_must_match(cls, v: str) -> str:
        if v != "1.0":
            raise ValueError(f"Unsupported schema version: {v}")
        return v


@dataclass
class Camp:
    """Relief camp capacity and allocation tracking."""

    name: str
    capacity: int
    allocated: int = 0
    vehicle_accessible: bool = True
    road: str | None = None
    allowed_vehicles: list[str] | None = None
    women_and_children: int = 0

    @property
    def remaining_capacity(self) -> int:
        return self.capacity - self.allocated


@dataclass
class Fund:
    """Restricted donor fund pool."""

    name: str
    pool: str
    amount: int
    release_date: datetime | None
    released: int = 0
    spent: int = 0

    @property
    def balance(self) -> int:
        return self.released - self.spent


@dataclass
class Vehicle:
    """Transport fleet vehicle."""

    name: str
    type: str
    payload_capacity: int
    cost_per_trip: int
    has_cold_box: bool = False
    has_generator: bool = False
    load: int = 0
    trips: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Road:
    """Road/route status and allowed vehicle types."""

    name: str
    closed: bool = False
    allowed_vehicles: list[str] = field(default_factory=list)
    in_use: bool = False


@dataclass
class MedicalAllocation:
    """Medical item or cold-chain assignment."""

    medicine_name: str
    requires_cold_chain: bool = False
    vehicle_name: str | None = None
    camp_name: str | None = None


@dataclass
class ShiftSlot:
    """Scheduled volunteer or doctor shift."""

    camp_name: str
    shift_name: str
    volunteers_assigned: int = 0
    hours: float = 0.0


@dataclass
class AreaResult:
    """Output produced by a single area solver."""

    area: str
    allocations: dict[str, Any]
    cost: int
    provenance: dict[str, list[int]]
    shortfalls: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    is_approximate: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "area": self.area,
            "allocations": self.allocations,
            "cost": self.cost,
            "provenance": self.provenance,
            "shortfalls": self.shortfalls,
            "assumptions": self.assumptions,
            "is_approximate": self.is_approximate,
        }


def _sum_numeric_tokens(entries: list[dict[str, Any]], key: str) -> int:
    return sum(
        int(e[key])
        for e in entries
        if isinstance(e.get(key), (int, float)) and not isinstance(e.get(key), bool)
    )


@dataclass
class PlanOutput:
    """Complete plan, trace, rejections, and blockers for CLI/UI/file export."""

    areas: dict[str, AreaResult]
    trace: list[dict[str, Any]]
    rejections: list[dict[str, Any]]
    blockers: list[dict[str, Any]]
    timestamp: datetime
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "areas": {name: result.to_dict() for name, result in self.areas.items()},
            "trace": self.trace,
            "rejections": self.rejections,
            "blockers": self.blockers,
            "warnings": self.warnings,
            "timestamp": self.timestamp.isoformat(),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2)

    def to_text(self) -> str:
        """Human-readable plan + trace for CLI and output/plan_and_trace.txt."""
        lines: list[str] = []
        lines.append("=" * 80)
        lines.append("FLOOD RELIEF PLAN")
        lines.append(f"Generated: {self.timestamp.isoformat()}")
        lines.append("=" * 80)
        lines.append("")

        if self.warnings:
            lines.append("WARNINGS:")
            for w in self.warnings:
                lines.append(f"  - {w}")
            lines.append("")

        for area_name, result in self.areas.items():
            lines.append(f"## {area_name.upper()}")
            if result.is_approximate:
                lines.append("[APPROXIMATE - greedy fallback]")
            lines.append("")
            lines.append(json.dumps(result.allocations, indent=2))
            lines.append(f"Cost: Rs {result.cost:,}")
            if result.shortfalls:
                lines.append("Shortfalls:")
                for sf in result.shortfalls:
                    lines.append(f"  - {sf}")
            if result.assumptions:
                lines.append("Assumptions:")
                for assume in result.assumptions:
                    lines.append(f"  - {assume}")
            lines.append("")

        lines.append("=" * 80)
        lines.append("TRACE")
        lines.append("=" * 80)
        for entry in self.trace:
            run_tag = entry.get("run_id", "initial")
            lines.append(
                f"{entry['seq']}. [{run_tag}] {entry['model']} | {entry['area']} | "
                f"in:{entry['tokens_in']} out:{entry['tokens_out']} total:{entry['tokens_total']}"
            )
            lines.append(f"   input: {entry.get('input', '')}")
            lines.append(f"   output: {entry.get('output', '')}")

        total_in = _sum_numeric_tokens(self.trace, "tokens_in")
        total_out = _sum_numeric_tokens(self.trace, "tokens_out")
        total_all = _sum_numeric_tokens(self.trace, "tokens_total")
        lines.append("")

        # Per-run / per-update token totals
        runs: dict[str, list[dict[str, Any]]] = {}
        for entry in self.trace:
            rid = str(entry.get("run_id", "initial"))
            runs.setdefault(rid, []).append(entry)
        for rid, entries in runs.items():
            r_in = _sum_numeric_tokens(entries, "tokens_in")
            r_out = _sum_numeric_tokens(entries, "tokens_out")
            r_tot = _sum_numeric_tokens(entries, "tokens_total")
            lines.append(f"RUN TOTAL ({rid}): in:{r_in} out:{r_out} total:{r_tot}")

        lines.append(f"GRAND TOTAL: in:{total_in} out:{total_out} total:{total_all}")

        if self.rejections:
            lines.append("")
            lines.append("=" * 80)
            lines.append("REJECTED MESSAGES")
            lines.append("=" * 80)
            for rej in self.rejections:
                lines.append(
                    f"Message #{rej['msg_id']} | Rule: {rej['rule']} | Reason: {rej['reason']}"
                )

        if self.blockers:
            lines.append("")
            lines.append("=" * 80)
            lines.append("BLOCKERS")
            lines.append("=" * 80)
            for blk in self.blockers:
                lines.append(f"{blk['description']}")

        return "\n".join(lines)
