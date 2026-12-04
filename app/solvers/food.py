"""Daily ration requirements and purchases within released food funds."""

from .base import BaseSolver, day, day_label, operation_days, pool_for, read, released, result


def rate_on(state, on):
    rate = read(state, "ration_rate")
    if isinstance(rate, dict):
        rate = read(rate, "value")
    for record in sorted(read(state, "ration_rates", ()) or (),
                         key=lambda item: str(read(item, "effective_from") or "")):
        effective = day(read(record, "effective_from"))
        if effective is None or (on is not None and effective <= on):
            rate = read(record, "value", read(record, "rate"))
    return rate


class FoodSolver(BaseSolver):
    area = "food"

    def solve(self, state, constraints):
        daily_kg = read(state, "family_count", 0) * read(state, "ration_kg_day", 0)
        schedule = []
        spent = funded_kg = 0
        shortfalls = []
        pool = pool_for(state, self.area)
        for index, on in enumerate(operation_days(state)):
            rate = rate_on(state, on)
            label = day_label(on, index)
            balance = released(state, pool, on)
            affordable = rate is not None and spent + daily_kg * rate <= balance
            cost = daily_kg * rate if affordable else 0
            spent += cost
            funded_kg += daily_kg if affordable else 0
            schedule.append({"day": label, "required_kg": daily_kg, "funded_kg": daily_kg if affordable else 0,
                             "rate": rate, "cost": cost, "released": balance, "cumulative_cost": spent})
            if daily_kg and not affordable:
                shortfalls.append(f"{label}: {daily_kg:g} kg unfunded or missing a supplier rate.")
        return result(self.area, {"pool": pool, "required_kg": daily_kg * len(schedule),
                                  "funded_kg": funded_kg, "days": schedule}, state,
                      ("family_count", "ration_kg_day", "ration_rate", "fund_pool:food"),
                      cost=spent, shortfalls=shortfalls)

    def invariants(self):
        return [self.released_food_funds]

    @staticmethod
    def released_food_funds(output):
        return all(row["cumulative_cost"] <= row["released"] and row["funded_kg"] <= row["required_kg"]
                   for row in output.allocations["days"])
