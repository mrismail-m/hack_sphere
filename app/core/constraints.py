"""Constraint types, authority hierarchy, and constraint checking."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from app.core.state import State

AREA_NAMES: frozenset[str] = frozenset(
    {"shelter", "food", "transport", "medical", "budget", "shifts"}
)

AUTHORITY_LEVELS: dict[str, int] = {
    "official": 10,
    "ngo": 8,
    "finance": 7,
    "donor": 6,
    "supplier": 6,
    "transport": 4,
    "driver": 4,
    "medical": 4,
    "volunteer": 4,
    "village": 2,
    "unknown": 1,
    "media": 1,
}


@dataclass
class Constraint:
    """Operational constraint extracted from a stakeholder message."""

    type: Literal["limit", "require", "forbid", "priority", "time_window"]
    subject: str
    value: Any
    scope: str | None = None
    source_msg_id: int | None = None


class ConstraintChecker:
    """Evaluates extracted constraints against the current relief state."""

    def __init__(self, state: State, constraints: list[Constraint]) -> None:
        self.state = state
        self.constraints = constraints

    def check_limit(self, constraint: Constraint) -> bool:
        """Verify numeric limit is not exceeded."""
        if constraint.subject == "vehicle.max_payload" and constraint.scope:
            vehicle = self.state.vehicles.get(constraint.scope)
            if vehicle is None:
                return True
            return vehicle.load <= float(constraint.value)
        if constraint.subject == "volunteer.max_hours":
            for shift in self.state.shifts:
                if shift.hours > float(constraint.value):
                    return False
        return True

    def check_forbid(self, constraint: Constraint) -> bool:
        """Verify forbidden action is not taken."""
        if constraint.subject == "road.closed" and constraint.scope:
            route = self.state.roads.get(constraint.scope)
            if route is None:
                return True
            return not (route.closed and route.in_use)
        return True

    def check_require(self, constraint: Constraint) -> bool:
        """Verify mandatory condition holds."""
        if constraint.subject == "medicine.cold_chain":
            for alloc in self.state.medical_allocations:
                if alloc.requires_cold_chain and alloc.vehicle_name:
                    vehicle = self.state.vehicles.get(alloc.vehicle_name)
                    if vehicle is None or not (vehicle.has_cold_box and vehicle.has_generator):
                        return False
        return True

    def check_all(self) -> tuple[bool, str | None]:
        """Run all constraint checks; return (passed, violation_message)."""
        for constraint in self.constraints:
            if constraint.type == "limit" and not self.check_limit(constraint):
                return False, f"Limit violated: {constraint.subject} in {constraint.scope}"
            if constraint.type == "forbid" and not self.check_forbid(constraint):
                return False, f"Forbidden action: {constraint.subject} in {constraint.scope}"
            if constraint.type == "require" and not self.check_require(constraint):
                return False, f"Requirement violated: {constraint.subject} in {constraint.scope}"
        return True, None
