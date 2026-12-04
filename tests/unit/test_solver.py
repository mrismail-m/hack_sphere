"""Tests against the solver boundary, with or without the backend checkout."""

import asyncio
import sys
import unittest
from dataclasses import dataclass, field
from datetime import date
from importlib.util import find_spec
from types import ModuleType
from unittest.mock import patch

from app.solvers.base import run_solvers_concurrently, solve_with_timeout
from app.solvers.food import FoodSolver
from app.solvers.shelter import ShelterSolver
from app.solvers.transport import TransportSolver


@dataclass
class ResultDouble:
    area: str
    allocations: dict
    cost: int
    provenance: dict
    shortfalls: list = field(default_factory=list)
    assumptions: list = field(default_factory=list)


def install_schema_double(test_case):
    if find_spec("app.validation.schema") is None:
        schema = ModuleType("app.validation.schema")
        schema.AreaResult = ResultDouble
        substitute = patch.dict(sys.modules, {"app.validation.schema": schema})
        substitute.start()
        test_case.addCleanup(substitute.stop)


class SolverTests(unittest.TestCase):
    def setUp(self):
        install_schema_double(self)
        self.state = {
            "family_count": 5,
            "people_per_family": 4,
            "women_children_ratio": 0.75,
            "start_date": date(2026, 7, 1),
            "camps": {
                "Riverside": {"capacity": 12, "vehicle_accessible": False, "road": "Trail"},
                "Library": {"capacity": 12},
            },
            "roads": {"Trail": {"closed": True, "allowed_vehicles": ["pickup"]}},
            "vehicles": {
                "Small pickup": {"type": "pickup", "payload_capacity": 50, "cost_per_trip": 8},
                "Cooler": {"type": "van", "payload_capacity": 75, "cost_per_trip": 12,
                           "has_generator": True, "has_cold_box": True},
            },
            "funds": {
                "Rations": {"pool": "food", "amount": 100},
                "Logistics": {"pool": "shelter_transport", "amount": 200},
                "Clinic": {"pool": "medical", "amount": 200},
            },
            "bedding_kit_cost": 12,
            "medicine_pack_cost": 5,
            "ration_kg_day": 2,
            "ration_rate": 1,
            "camp_open": 9,
            "camp_close": 19,
            "shift_hours": 5,
            "volunteers_per_shift": 2,
            "volunteer_max_hours": 8,
            "volunteers": 8,
            "doctor_cutoff": 16,
            "provenance": {"family_count": [31]},
        }

    def test_shelter_capacity_is_measured_in_people(self):
        output = ShelterSolver().solve(self.state, [])
        camps = output.allocations["camps"]
        self.assertEqual(camps["Library"]["people"], 12)
        self.assertEqual(camps["Riverside"]["people"], 8)
        self.assertEqual(camps["Library"]["women_and_children"], 9)
        self.assertIn(31, output.provenance["camps"])

    def test_future_funds_and_prices_apply_on_their_date(self):
        self.state["funds"]["Rations"]["release_date"] = date(2026, 7, 3)
        self.state["ration_rates"] = [{"effective_from": "2026-07-04", "value": 3}]
        food = FoodSolver().solve(self.state, [])
        self.assertEqual([day["funded_kg"] for day in food.allocations["days"]], [0, 0, 10, 10, 10])
        self.assertEqual(food.cost, 70)

    def test_full_run_propagates_results_and_honors_limits(self):
        names = ["budget", "transport", "shelter", "shifts", "food", "medical"]
        results = asyncio.run(run_solvers_concurrently(names, self.state, [], 5))
        trips = results["transport"].allocations["trips"]
        terminal = [trip for trip in trips if trip["camp"] == "Riverside"]
        self.assertTrue(terminal)
        self.assertTrue(all(trip["vehicle"] == "Small pickup" for trip in terminal))
        self.assertEqual(results["medical"].allocations["referrals"], {"Riverside": ["Library"]})
        self.assertTrue(all(shift["end"] == 16 for shift in results["shifts"].allocations["doctor_rota"]))
        self.assertFalse(results["shifts"].shortfalls)
        self.assertEqual(results["budget"].allocations["pools"]["shelter_transport"]["balance"], 112)

    def test_selective_update_uses_unchanged_areas(self):
        areas = asyncio.run(run_solvers_concurrently(["shelter", "food", "transport"], self.state, [], 5))
        self.state["area_results"] = areas
        self.state["ration_rate"] = 2
        updated = asyncio.run(run_solvers_concurrently(["food", "budget"], self.state, [], 5))
        self.assertEqual(set(updated), {"food", "budget"})
        self.assertEqual(updated["food"].cost, 100)
        self.assertEqual(updated["budget"].allocations["pools"]["shelter_transport"]["balance"], 112)

    def test_deadline_fallback_keeps_valid_payloads(self):
        self.state["area_results"] = {"food": FoodSolver().solve(self.state, [])}
        output = asyncio.run(solve_with_timeout(TransportSolver(), self.state, [], 0))
        self.assertTrue(getattr(output, "is_approximate", False))
        self.assertTrue(TransportSolver().safe_trips(output))
