"""Fact-to-area dependency graph for incremental recomputation."""

from __future__ import annotations

from app.core.constraints import AREA_NAMES

DEPENDENCIES: dict[str, set[str]] = {
    "food": {
        "family_count",
        "ration_rate",
        "fund_pool:food",
    },
    "transport": {
        "family_count",
        "vehicle",
        "road",
        "fund_pool:transport",
    },
    "medical": {
        "doctor_hours",
        "family_count",
        "vehicle",
        "road",
        "fund_pool:medical",
    },
    "shelter": {
        "shelter_details",
        "family_count",
        "camp_capacity",
    },
    "budget": {
        "family_count",
        "ration_rate",
        "road",
        "vehicle",
        "fund_pool:*",
    },
    "shifts": {
        "doctor_hours",
        "volunteer_count",
        "hours",
    },
}

ALL_FACT_KEYS: frozenset[str] = frozenset().union(*DEPENDENCIES.values())


def get_affected_areas(changed_facts: set[str]) -> list[str]:
    """Return sorted list of areas affected by changed_facts via DFS with cycle detection."""
    if "operation" in changed_facts:
        return sorted(AREA_NAMES)
    visited: set[str] = set()
    stack: list[str] = []

    def dfs(area: str) -> None:
        if area in stack:
            cycle = " -> ".join(stack + [area])
            raise ValueError(f"Circular dependency detected: {cycle}")
        if area in visited:
            return

        stack.append(area)
        visited.add(area)

        for other_area, deps in DEPENDENCIES.items():
            if area in deps or any(dep.startswith(f"{area}:") for dep in deps):
                dfs(other_area)

        stack.pop()

    for fact in changed_facts:
        for area, deps in DEPENDENCIES.items():
            if (
                fact in deps
                or any(dep.startswith(fact) for dep in deps)
                or (fact.startswith("fund_pool:") and "fund_pool:*" in deps)
            ):
                dfs(area)

    return sorted(visited)


def check_cycles() -> None:
    """Validate that the dependency graph has no cycles. Called once at startup."""
    for area in sorted(AREA_NAMES):
        visited: set[str] = set()
        stack: list[str] = []

        def visit(node: str) -> None:
            if node in stack:
                raise ValueError(f"Cycle: {' -> '.join(stack + [node])}")
            if node in visited:
                return
            stack.append(node)
            visited.add(node)
            for dep in DEPENDENCIES.get(node, set()):
                if dep in AREA_NAMES:
                    visit(dep)
            stack.pop()

        visit(area)
