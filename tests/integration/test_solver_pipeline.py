"""Plan-level integration checks starting at the reader-to-solver boundary."""

import asyncio
import json
import unittest
from pathlib import Path

from app.solvers.base import run_solvers_concurrently
from tests.unit.test_solver import install_schema_double

AREAS = ["shelter", "food", "transport", "medical", "shifts", "budget"]
SAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "sample_solver_state.json"


class PlanSolverTests(unittest.TestCase):
    def setUp(self):
        install_schema_double(self)
        self.state = json.loads(SAMPLE.read_text(encoding="utf-8-sig"))

    def run_areas(self, areas):
        return asyncio.run(run_solvers_concurrently(areas, self.state, [], 5))

    def test_sample_plan(self):
        output = self.run_areas(AREAS)
        camps = output["shelter"].allocations["camps"]
        self.assertEqual({key: camp["families"] for key, camp in camps.items()},
                         {"Govt Girls School": 50, "Community Hall": 40, "BHU grounds": 22})
        self.assertEqual(output["food"].allocations["required_kg"], 1680)
        self.assertEqual(output["food"].cost, 436800)
        self.assertEqual(output["medical"].cost, 196000)
        self.assertEqual(output["shelter"].cost, 280000)
        self.assertEqual(output["transport"].cost, 54000)
        self.assertEqual(output["budget"].allocations["pools"]["shelter_transport"]["balance"], 116000)
        self.assertEqual(len(output["shifts"].allocations["shifts"]), 30)
        self.assertTrue(all(len(row["volunteers"]) == 4 for row in output["shifts"].allocations["shifts"]))

    def test_only_affected_areas_recompute_on_new_supplier_rate(self):
        prior = self.run_areas(AREAS)
        self.state["area_results"] = prior
        self.state["ration_rate"] = 280
        updated = self.run_areas(["food", "budget"])
        self.assertEqual(set(updated), {"food", "budget"})
        self.assertEqual(updated["food"].cost, 470400)
        self.assertEqual(updated["budget"].allocations["pools"]["shelter_transport"]["balance"], 116000)
