"""Camp assignments and bedding requirements."""

from math import ceil, floor

from .base import BaseSolver, named, operation_days, pool_for, read, released, result


def camp_assignments(state):
    remaining = read(state, "family_count", 0)
    people_per_family = read(state, "people_per_family", 0) or 0
    proportion = read(state, "women_children_ratio", read(state, "women_and_children_ratio"))
    if proportion is not None and proportion > 1:
        proportion /= 100
    camps = named(state, "camps")
    order = sorted(camps, key=lambda name: (not read(camps[name], "vehicle_accessible", True), -read(camps[name], "capacity"), name))
    assignments = {}
    for name in order:
        camp = camps[name]
        capacity = read(camp, "capacity")
        count = min(remaining, floor(capacity / people_per_family)) if people_per_family else 0
        people = ceil(count * people_per_family)
        assignments[name] = {
            "families": count,
            "people": people,
            "capacity": capacity,
            "women_and_children": ceil(people * proportion) if proportion is not None else None,
            "separate_women_and_children_section": True,
            "vehicle_accessible": read(camp, "vehicle_accessible", True),
        }
        remaining -= count
    return assignments, remaining


class ShelterSolver(BaseSolver):
    area = "shelter"

    def solve(self, state, constraints):
        camps, remaining = camp_assignments(state)
        kits = sum(camp["families"] for camp in camps.values())
        price = read(state, "bedding_kit_cost", read(state, "bedding_cost"))
        pool = pool_for(state, self.area)
        dates = operation_days(state)
        available = released(state, pool, dates[0] if dates else None)
        funded = min(kits, int(available // price)) if price else (kits if price == 0 else 0)
        shortfalls = [f"{remaining} families could not be assigned to camps."] if remaining else []
        if funded < kits:
            shortfalls.append(f"{kits - funded} bedding kits are unfunded.")
        return result(self.area, {"camps": camps, "pool": pool, "bedding_kits": funded,
                                  "required_kits": kits, "unallocated_families": remaining},
                      state, ("camp_capacity", "family_count", "people_per_family", "women_children_ratio", "bedding_kit_cost"),
                      cost=funded * (price or 0), shortfalls=shortfalls)

    def invariants(self):
        return [self.camp_capacity]

    @staticmethod
    def camp_capacity(output):
        return all(camp["people"] <= camp["capacity"] and camp["separate_women_and_children_section"]
                   for camp in output.allocations["camps"].values())
