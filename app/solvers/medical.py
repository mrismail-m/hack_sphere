"""Medical allocations, referrals, and the daily doctor rota."""

from math import ceil

from .base import BaseSolver, day_label, operation_days, pool_for, prior_result, read, released, result
from .shelter import camp_assignments


class MedicalSolver(BaseSolver):
    area = "medical"

    def solve(self, state, constraints):
        camps = camp_assignments(state)[0]
        dates = operation_days(state)
        pool = pool_for(state, self.area)
        available = released(state, pool, dates[0] if dates else None)
        price = read(state, "medicine_pack_cost")
        total_people = ceil(read(state, "family_count", 0) * read(state, "people_per_family", 0))
        packs = min(total_people, int(available // price)) if price else (total_people if price == 0 else 0)
        transport = read(prior_result(state, "transport"), "allocations", {})
        reachable = read(transport, "cold_chain_camps", [])
        referrals = {name: reachable for name, camp in camps.items() if camp["people"] and name not in reachable}
        cutoff = read(state, "doctor_end", read(state, "doctor_cutoff"))
        start = read(state, "doctor_start", read(state, "camp_open"))
        max_hours = read(state, "doctor_max_hours")
        destinations = [name for name, camp in camps.items() if camp["people"]]
        rota = []
        if destinations and start is not None and cutoff is not None:
            end = min(cutoff, start + max_hours) if max_hours is not None else cutoff
            if end > start:
                for index, on in enumerate(dates):
                    rota.append({"day": day_label(on, index), "camp": destinations[index % len(destinations)],
                                 "start": start, "end": end})
        shortfalls = [f"{total_people - packs} medicine packs are unfunded."] if packs < total_people else []
        if referrals:
            shortfalls += [f"{name}: cold-chain delivery unavailable." for name in referrals]
        if destinations and not rota:
            shortfalls.append("Doctor coverage is awaiting a valid availability window.")
        return result(self.area, {"pool": pool, "medicine_packs": packs, "required_packs": total_people,
                                  "referrals": referrals, "doctor_rota": rota,
                                  "doctor_cutoff": cutoff, "doctor_max_hours": max_hours,
                                  "available": available}, state,
                      ("family_count", "people_per_family", "medicine_pack_cost", "doctor_hours", "vehicle", "road", "fund_pool:medical"),
                      cost=packs * (price or 0), shortfalls=shortfalls,
                      assumptions=("The doctor is assigned to at most one camp per day.",))

    def invariants(self):
        return [self.medical_limits]

    @staticmethod
    def medical_limits(output):
        data = output.allocations
        cutoff = data["doctor_cutoff"]
        max_hours = data["doctor_max_hours"]
        return output.cost <= data["available"] and all(
            row["start"] < row["end"] <= cutoff
            and (max_hours is None or row["end"] - row["start"] <= max_hours)
            for row in data["doctor_rota"]
        )
