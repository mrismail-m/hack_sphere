"""Physical and logical feasibility constraint enforcement."""

from __future__ import annotations

from typing import Any

from app.core.constraints import Constraint, ConstraintChecker
from app.core.state import State


def find_constraint(
    constraints: list[Constraint],
    ctype: str,
    subject: str,
) -> Constraint | None:
    """Return the first constraint matching type and subject."""
    for constraint in constraints:
        if constraint.type == ctype and constraint.subject == subject:
            return constraint
    return None


def format_rejection(
    msg_id: int | str,
    rule: str,
    rule_value: Any,
    rule_source_msg_id: int | str,
    requested: Any,
) -> str:
    """Format rejection reason in standard audit format."""
    return (
        f"REJECTED msg #{msg_id} | rule: {rule} ({rule_value}, from msg #{rule_source_msg_id}) | "
        f"requested: {requested} | plan unchanged"
    )


def check_feasibility(state: State, constraints: list[Constraint]) -> tuple[bool, str | None]:
    """Verify all physical and logical constraints against the candidate state."""
    checker = ConstraintChecker(state, constraints)
    passed, violation = checker.check_all()
    if not passed:
        return False, violation

    # Vehicle payload limits
    for vehicle_name, vehicle in state.vehicles.items():
        if vehicle.load > vehicle.payload_capacity:
            return False, (
                f"Vehicle {vehicle_name} exceeds payload capacity: "
                f"{vehicle.load} kg > {vehicle.payload_capacity} kg"
            )
        limit_constraint = find_constraint(constraints, "limit", f"vehicle.{vehicle_name}.payload")
        if limit_constraint and vehicle.load > float(limit_constraint.value):
            return False, (
                f"Vehicle {vehicle_name} exceeds payload: "
                f"{vehicle.load} kg > {limit_constraint.value} kg"
            )

    # Road closures
    for route_name, route in state.roads.items():
        if route.closed and route.in_use:
            return False, f"Route {route_name} is closed but assigned"

    # Cold chain requirement
    for allocation in state.medical_allocations:
        if allocation.requires_cold_chain and allocation.vehicle_name:
            vehicle = state.vehicles.get(allocation.vehicle_name)
            if vehicle is None or not (vehicle.has_cold_box and vehicle.has_generator):
                return False, (
                    f"Medicine {allocation.medicine_name} requires cold chain with generator "
                    f"but vehicle {allocation.vehicle_name} lacks cold box/generator"
                )

    # Fund pool isolation / balance
    for pool_name, pool in state.funds.items():
        if pool.spent > pool.released:
            return False, f"Fund pool {pool_name} overspent: {pool.spent} > {pool.released}"

    # Volunteer work hours
    for shift in state.shifts:
        if shift.hours > 16:
            return False, f"Shift exceeds max 16 hours: {shift.hours}"

    return True, None
