"""Restricted-pool accounting for the complete or incremental plan."""

from .base import BaseSolver, named, operation_days, pool_for, prior_result, read, released, result


class BudgetSolver(BaseSolver):
    area = "budget"

    def solve(self, state, constraints):
        dates = operation_days(state)
        end = dates[-1] if dates else None
        pools = {}
        for fund in named(state, "funds").values():
            name = read(fund, "pool")
            pools.setdefault(name, {"committed": 0, "released": released(state, name, end), "spend_by_area": {}})
            pools[name]["committed"] += read(fund, "amount", 0)
        for area in ("shelter", "food", "transport", "medical"):
            entry = prior_result(state, area)
            cost = read(entry, "cost", 0)
            if cost:
                pool = read(read(entry, "allocations", {}), "pool") or pool_for(state, area)
                pools.setdefault(pool, {"committed": 0, "released": 0, "spend_by_area": {}})
                pools[pool]["spend_by_area"][area] = cost
        shortfalls = []
        for name, data in pools.items():
            data["spent"] = sum(data["spend_by_area"].values())
            data["balance"] = data["released"] - data["spent"]
            if data["balance"] < 0:
                shortfalls.append(f"{name}: released funding is short by {abs(data['balance']):g}.")
        return result(self.area, {"pools": pools}, state,
                      ("fund", "family_count", "ration_rate", "vehicle", "road"),
                      cost=sum(row["spent"] for row in pools.values()), shortfalls=shortfalls)

    def invariants(self):
        return [self.pool_balances]

    @staticmethod
    def pool_balances(output):
        return all(0 <= pool["balance"] == pool["released"] - sum(pool["spend_by_area"].values())
                   for pool in output.allocations["pools"].values())
