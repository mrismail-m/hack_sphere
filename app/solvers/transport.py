"""Route and payload planning for funded food and cold-chain shipments."""

from math import ceil
import re

from .base import BaseSolver, named, operation_days, pool_for, prior_result, read, released, result
from .shelter import camp_assignments


def vehicle_labels(*names):
    labels = {name.strip().casefold() for name in names}
    for name in names:
        labels.update(re.findall(r"\b(?:truck|pickup|van)\b", name.casefold()))
    return labels


def allowed_vehicles(state, camp):
    destination = named(state, "camps").get(camp)
    route = named(state, "roads").get(camp)
    if route is None and destination:
        route = named(state, "roads").get(read(destination, "road"))
    allowed = read(route, "allowed_vehicles") or read(destination, "allowed_vehicles")
    if read(route, "closed", False) and not allowed:
        return []
    if allowed is None and not read(destination, "vehicle_accessible", True):
        return []
    allowed_types = vehicle_labels(*allowed) if allowed else set()
    return [
        (name, vehicle) for name, vehicle in sorted(named(state, "vehicles").items())
        if read(vehicle, "payload_capacity", 0) > 0
        and (not allowed_types or allowed_types & vehicle_labels(name, read(vehicle, "type", "")))
    ]


def powered(vehicle):
    return read(vehicle, "has_cold_box", False) and read(vehicle, "has_generator", False)


def best_mix(vehicles, load):
    """Find the cheapest mix of the smallest possible number of trips."""
    maximum = max(read(vehicle, "payload_capacity") for _, vehicle in vehicles)
    count = ceil(load / maximum)
    needed_slack = count * maximum - load
    choices = {0: (0, ())}
    for _ in range(count):
        next_choices = {}
        for slack, (cost, picks) in choices.items():
            for index, (_, vehicle) in enumerate(vehicles):
                total_slack = slack + maximum - read(vehicle, "payload_capacity")
                if total_slack > needed_slack:
                    continue
                candidate = (cost + read(vehicle, "cost_per_trip", 0), (*picks, index))
                if total_slack not in next_choices or candidate < next_choices[total_slack]:
                    next_choices[total_slack] = candidate
        choices = next_choices
    return [vehicles[index] for index in min(choices.values())[1]]


class TransportSolver(BaseSolver):
    area = "transport"

    def solve(self, state, constraints):
        return self._build(state, best_mix)

    def fast_solve(self, state, constraints):
        def greedy(vehicles, load):
            choice = max(vehicles, key=lambda row: (read(row[1], "payload_capacity"),
                                                     -read(row[1], "cost_per_trip", 0)))
            return [choice] * ceil(load / read(choice[1], "payload_capacity"))

        return self._build(state, greedy)

    def _build(self, state, choose):
        camps = camp_assignments(state)[0]
        shelter = prior_result(state, "shelter")
        food = prior_result(state, "food")
        pool = pool_for(state, self.area)
        dates = operation_days(state)
        available = released(state, pool, dates[0] if dates else None)
        if pool == pool_for(state, "shelter"):
            available = max(0, available - read(shelter, "cost", 0))
        family_count = read(state, "family_count", 0)
        food_kg = read(read(food, "allocations", {}), "funded_kg", 0)
        trips, shortfalls, cold_chain_camps = [], [], []
        spent = 0
        for name, camp in sorted(camps.items(), key=lambda row: row[1]["vehicle_accessible"]):
            if not camp["families"]:
                continue
            fleet = allowed_vehicles(state, name)
            remaining = food_kg * camp["families"] / family_count if family_count else 0
            for vehicle_name, vehicle in choose(fleet, remaining) if fleet and remaining else ():
                capacity = read(vehicle, "payload_capacity")
                cost = read(vehicle, "cost_per_trip", 0)
                if spent + cost > available:
                    break
                load = min(remaining, capacity)
                trips.append({"camp": name, "vehicle": vehicle_name, "kind": "food", "load_kg": load,
                              "capacity_kg": capacity, "cost": cost})
                spent += cost
                remaining -= load
            if remaining > 0.000001:
                shortfalls.append(f"{name}: {remaining:g} kg of funded food lacks affordable transport.")

            cold_fleet = [item for item in fleet if powered(item[1])]
            if not cold_fleet:
                continue
            vehicle_name, vehicle = min(cold_fleet, key=lambda row: read(row[1], "cost_per_trip", 0))
            cost = read(vehicle, "cost_per_trip", 0)
            if spent + cost <= available:
                trips.append({"camp": name, "vehicle": vehicle_name, "kind": "cold_chain", "load_kg": None,
                              "capacity_kg": read(vehicle, "payload_capacity"), "cost": cost,
                              "has_cold_box": True, "has_generator": True})
                cold_chain_camps.append(name)
                spent += cost
        return result(self.area, {"pool": pool, "trips": trips, "cold_chain_camps": cold_chain_camps,
                                  "available": available}, state,
                      ("vehicle", "road", "camp_capacity", "family_count", "fund_pool:transport"),
                      cost=spent, shortfalls=shortfalls,
                      assumptions=("One destination per trip. Food is scheduled as a bulk delivery.",
                                   "Cold-chain trips are provisional until shipment weight is confirmed."))

    def invariants(self):
        return [self.safe_trips]

    @staticmethod
    def safe_trips(output):
        return output.cost <= output.allocations["available"] and all(
            (trip["load_kg"] is None or 0 <= trip["load_kg"] <= trip["capacity_kg"])
            and (trip["kind"] != "cold_chain" or (trip["has_cold_box"] and trip["has_generator"]))
            for trip in output.allocations["trips"]
        )
