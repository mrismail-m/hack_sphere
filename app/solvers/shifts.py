"""Volunteer coverage and doctor assignments in the shift view."""

from .base import BaseSolver, day_label, named, operation_days, prior_result, read, result


class ShiftsSolver(BaseSolver):
    area = "shifts"

    def solve(self, state, constraints):
        volunteers = read(state, "volunteers", read(state, "volunteer_count", 0))
        if isinstance(volunteers, int):
            volunteers = [f"Volunteer {i + 1}" for i in range(volunteers)]
        volunteers = list(dict.fromkeys(volunteers or ()))
        start = read(state, "camp_open")
        stop = read(state, "camp_close")
        duration = read(state, "shift_hours")
        cap = read(state, "volunteer_max_hours")
        minimum = read(state, "volunteers_per_shift", 0)
        doctor = read(read(prior_result(state, "medical"), "allocations", {}), "doctor_rota", [])
        shortfalls, shifts = [], []
        if None in (start, stop, duration, cap) or not duration or stop <= start:
            shortfalls.append("Volunteer shifts need a valid operating window, duration, and daily cap.")
        else:
            for index, on in enumerate(operation_days(state)):
                label = day_label(on, index)
                hours = dict.fromkeys(volunteers, 0)
                begin = start
                while begin < stop:
                    end = min(begin + duration, stop)
                    length = end - begin
                    assigned_this_shift = set()
                    for camp in sorted(named(state, "camps")):
                        eligible = [person for person in volunteers
                                    if person not in assigned_this_shift and hours[person] + length <= cap]
                        crew = sorted(eligible, key=hours.__getitem__)[:minimum]
                        for person in crew:
                            hours[person] += length
                        assigned_this_shift.update(crew)
                        shifts.append({"day": label, "camp": camp, "start": begin, "end": end, "volunteers": crew,
                                       "required": minimum})
                        if len(crew) < minimum:
                            shortfalls.append(f"{label} {camp} {begin:g}: {minimum - len(crew)} volunteer slots unfilled.")
                    begin = end
        return result(self.area, {"shifts": shifts, "doctor_rota": doctor, "daily_limit": cap},
                      state, ("volunteer_count", "hours", "doctor_hours", "camp_capacity"), shortfalls=shortfalls)

    def invariants(self):
        return [self.volunteer_hours]

    @staticmethod
    def volunteer_hours(output):
        hours, slots = {}, set()
        for row in output.allocations["shifts"]:
            for volunteer in row["volunteers"]:
                slot = row["day"], row["start"], volunteer
                if slot in slots:
                    return False
                slots.add(slot)
                key = row["day"], volunteer
                hours[key] = hours.get(key, 0) + row["end"] - row["start"]
                if hours[key] > output.allocations["daily_limit"]:
                    return False
        return True
