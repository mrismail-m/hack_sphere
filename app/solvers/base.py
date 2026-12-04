"""Shared interface and execution order for the deterministic plan solvers."""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.validation.schema import AreaResult

logger = logging.getLogger(__name__)


def read(obj, key, default=None):
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def named(state, key):
    return read(state, key, {}) or {}


def day(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        return date.fromisoformat(value[:10])
    return value


def operation_days(state):
    start = day(read(state, "start_date", read(state, "operation_start")))
    count = read(state, "operation_days", 5)
    return [start + timedelta(days=i) if start else None for i in range(count)]


def pool_for(state, area):
    if area in {"shelter", "transport"}:
        pools = {read(fund, "pool") for fund in named(state, "funds").values()}
        if area not in pools:
            for pool in sorted(pools - {None}):
                if set(pool.lower().replace("+", " ").replace("_", " ").split()) >= {"shelter", "transport"}:
                    return pool
            for fund in named(state, "funds").values():
                if area in (read(fund, "allowed_areas") or ()):
                    return read(fund, "pool")
    return area


def released(state, pool, on):
    total = 0
    for fund in named(state, "funds").values():
        if read(fund, "pool") != pool:
            continue
        release_date = day(read(fund, "release_date"))
        if not release_date or (on and release_date <= on):
            total += read(fund, "amount", 0)
        elif on is None:
            total += read(fund, "released", 0)
    return total


def source_ids(state, *keys):
    provenance = read(state, "provenance", {}) or {}
    ids = set()
    for key in keys:
        sources = provenance.get(key, ())
        if isinstance(sources, int):
            ids.add(sources)
        elif sources:
            ids.update(source for source in sources if isinstance(source, int))
    return sorted(ids)


def result(area, allocations, state, keys, *, cost=0, shortfalls=(), assumptions=()):
    from app.validation.schema import AreaResult

    return AreaResult(
        area=area,
        allocations=allocations,
        cost=cost,
        provenance={key: source_ids(state, *keys) for key in allocations},
        shortfalls=list(shortfalls),
        assumptions=list(assumptions),
    )


def prior_result(state, area):
    for key in ("area_results", "areas", "plan"):
        collection = read(state, key)
        areas = read(collection, "areas", collection)
        if isinstance(areas, Mapping) and area in areas:
            return areas[area]
    return None


def day_label(value, index):
    return value.isoformat() if value else f"Day {index + 1}"


class BaseSolver(ABC):
    @property
    @abstractmethod
    def area(self) -> str:
        """The operational area this solver owns."""

    @abstractmethod
    def solve(self, state, constraints) -> AreaResult:
        """Compute an allocation from a read-only state snapshot."""

    def fast_solve(self, state, constraints) -> AreaResult:
        """Deterministic solvers may reuse their bounded normal algorithm."""
        return self.solve(state, constraints)

    @abstractmethod
    def invariants(self) -> list[Callable[[AreaResult], bool]]:
        """Checks run on every returned allocation, including fallbacks."""

    def check_invariants(self, allocation: AreaResult) -> tuple[bool, str | None]:
        for check in self.invariants():
            try:
                if not check(allocation):
                    return False, f"{self.area}: invariant {check.__name__} failed"
            except Exception as error:
                return False, f"{self.area}: invariant {check.__name__} raised {error}"
        return True, None


async def solve_with_timeout(solver, state, constraints, deadline) -> AreaResult:
    """Run with a timeout in seconds and validate either result before returning."""
    needs_fallback = deadline <= 0
    if not needs_fallback:
        task = asyncio.create_task(asyncio.to_thread(solver.solve, state, constraints))
        done, _ = await asyncio.wait({task}, timeout=min(deadline, 45))
        needs_fallback = not done
        if needs_fallback:
            task.cancel()
        else:
            allocation = task.result()
    if needs_fallback:
        logger.warning("%s solver reached its deadline; using fast allocation", solver.area)
        allocation = solver.fast_solve(state, constraints)
        allocation.assumptions.append("Approximate allocation after solver deadline.")
        if hasattr(allocation, "__dict__") or hasattr(allocation, "is_approximate"):
            allocation.is_approximate = True

    valid, reason = solver.check_invariants(allocation)
    if not valid:
        raise ValueError(reason)
    return allocation


async def run_solvers_concurrently(affected_areas, state, constraints, deadline):
    """Run independent branches together and pass their results to dependents."""
    from .budget import BudgetSolver
    from .food import FoodSolver
    from .medical import MedicalSolver
    from .shelter import ShelterSolver
    from .shifts import ShiftsSolver
    from .transport import TransportSolver

    solvers = {solver.area: solver for solver in (
        ShelterSolver(), FoodSolver(), TransportSolver(), MedicalSolver(),
        BudgetSolver(), ShiftsSolver(),
    )}
    dependencies = {
        "food": {"shelter"},
        "transport": {"shelter", "food"},
        "medical": {"shelter", "transport"},
        "shifts": {"medical"},
        "budget": {"shelter", "food", "transport", "medical"},
    }
    remaining = dict.fromkeys(affected_areas)
    results = {}
    loop = asyncio.get_running_loop()
    expires = loop.time() + min(deadline, 45)

    async def run(area, snapshot):
        return await solve_with_timeout(
            solvers[area], snapshot, constraints, expires - loop.time(),
        )

    while remaining:
        ready = [area for area in remaining if not dependencies.get(area, set()).intersection(remaining)]
        merged = {area: prior_result(state, area) for area in solvers}
        merged.update(results)
        snapshot = SimpleNamespace(area_results=merged)
        if isinstance(state, Mapping):
            snapshot.__dict__.update({key: value for key, value in state.items() if key != "area_results"})
        else:
            snapshot = _SolverState(state, merged)
        batch = await asyncio.gather(*(run(area, snapshot) for area in ready))
        results.update(zip(ready, batch))
        for area in ready:
            del remaining[area]
    return results


class _SolverState:
    def __init__(self, state, area_results):
        self._state = state
        self.area_results = area_results

    def __getattr__(self, key):
        return getattr(self._state, key)
