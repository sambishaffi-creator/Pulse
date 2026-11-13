from app.utils.time_utils import local_today, local_now
"""Adaptive Study Planning engine.

The scheduler remains intentionally rule-based/fuzzy: no trained ML model or
LLM is used. Exact availability is handled by a greedy bin-packing heuristic
and topic urgency is still computed by the existing fuzzy inference engine.
"""
from datetime import date, datetime, time, timedelta
from app.services.fuzzy_logic import triangular, trapezoidal, centroid_defuzzify

_DIFFICULTY_SCORE = {"Low": 20, "Medium": 55, "High": 90}
MIN_SESSION_MINUTES = 20


def _mastery_membership(m, threshold=70.0):
    weak_edge = threshold * 0.85
    strong_edge = min(threshold + 15, 99)
    return {
        "weak": trapezoidal(m, -1, 0, weak_edge * 0.6, weak_edge),
        "developing": triangular(m, weak_edge * 0.7, threshold - 5, strong_edge),
        "strong": trapezoidal(m, threshold, strong_edge, 100, 101),
    }


def _proximity_membership(days_to_exam):
    return {
        "imminent": trapezoidal(days_to_exam, -1, 0, 5, 14),
        "approaching": triangular(days_to_exam, 7, 21, 45),
        "distant": trapezoidal(days_to_exam, 30, 60, 9999, 10000),
    }


def _difficulty_membership(score):
    return {
        "easy": trapezoidal(score, -1, 0, 25, 45),
        "moderate": triangular(score, 30, 55, 75),
        "hard": trapezoidal(score, 60, 80, 100, 101),
    }


_OUTPUT = {"minimal": 0.5, "low": 1, "moderate": 2, "high": 3.5, "maximum": 5}


def compute_sessions_per_week(mastery: float, days_to_exam: int, difficulty_level: str, mastery_threshold: float = 70.0) -> float:
    """Existing fuzzy urgency engine; deliberately unchanged in behaviour."""
    days_to_exam = max(days_to_exam, 0)
    diff_score = _DIFFICULTY_SCORE.get(difficulty_level, 55)

    m = _mastery_membership(mastery, mastery_threshold)
    p = _proximity_membership(days_to_exam)
    d = _difficulty_membership(diff_score)

    activations = []
    activations.append((_OUTPUT["maximum"], min(m["weak"], p["imminent"])))
    activations.append((_OUTPUT["high"], min(m["weak"], p["approaching"])))
    activations.append((_OUTPUT["high"], min(m["weak"], p["distant"])))
    activations.append((_OUTPUT["high"], min(m["weak"], d["hard"])))
    activations.append((_OUTPUT["high"], min(m["developing"], p["imminent"])))
    activations.append((_OUTPUT["moderate"], min(m["developing"], p["approaching"])))
    activations.append((_OUTPUT["moderate"], min(m["developing"], d["hard"])))
    activations.append((_OUTPUT["low"], min(m["developing"], p["distant"], d["easy"])))
    activations.append((_OUTPUT["moderate"], min(m["strong"], p["imminent"])))
    activations.append((_OUTPUT["low"], min(m["strong"], p["approaching"])))
    activations.append((_OUTPUT["minimal"], min(m["strong"], p["distant"])))
    activations.append((_OUTPUT["low"], min(m["strong"], d["hard"])))

    crisp = centroid_defuzzify(activations, domain_min=0, domain_max=6, steps=61)
    return round(max(crisp, 0.25), 2)


def generate_timetable_for_units(units, available_hours_per_day: float, session_minutes=45, weeks=1, mastery_threshold: float = 70.0):
    """Legacy flat-hours fallback retained for students without windows."""
    today = local_today()
    weekly_demand = []
    for u in units:
        days_to_exam = (u["exam_date"] - today).days
        spw = compute_sessions_per_week(u["mastery"], days_to_exam, u["difficulty_level"], mastery_threshold)
        weekly_demand.append((u, spw))

    total_minutes_needed = sum(spw * session_minutes for _, spw in weekly_demand) * weeks
    available_minutes = available_hours_per_day * 60 * 7 * weeks
    scale = available_minutes / total_minutes_needed if available_minutes > 0 and total_minutes_needed > available_minutes else 1.0

    entries = []
    day_cycle = [1, 3, 5, 0, 2, 4, 6]
    for week in range(weeks):
        for u, spw in weekly_demand:
            scaled_sessions = max(1, round(spw * scale)) if spw >= 0.5 else 0
            for i in range(scaled_sessions):
                offset_days = day_cycle[i % 7] + week * 7
                entries.append({
                    "topic_id": u["topic_id"],
                    "scheduled_date": today + timedelta(days=offset_days + 1),
                    "duration_minutes": session_minutes,
                })
    return entries


def _overlaps(start_dt, end_dt, blackout_start, blackout_end):
    return start_dt < blackout_end and end_dt > blackout_start


def _merge_segments(segments):
    """Union of (start, end) time segments: overlapping or touching ones become one."""
    merged = []
    for start, end in sorted((s, e) for s, e in segments if e > s):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _expand_windows_to_slots(availability_windows, unavailable_periods=None, weeks=1):
    """Expand recurring windows into chronological clock-time slots.

    This intentionally uses a simple policy: a blackout touching any part of
    a segment removes the whole segment. It is predictable and easy to test.
    """
    unavailable_periods = unavailable_periods or []
    today = local_today()
    slots = []
    for day_offset in range(1, weeks * 7 + 1):
        current_date = today + timedelta(days=day_offset)
        weekday = current_date.weekday()
        day_segments = []
        for window in availability_windows:
            if int(window.get("day_of_week", -1)) != weekday:
                continue
            start = window["start_time"]
            end = window["end_time"]
            segments = [(start, end)]
            bs = window.get("break_start_time")
            be = window.get("break_end_time")
            if bs and be and start <= bs < be <= end:         # a break outside the window (or backwards) is ignored
                segments = [(start, bs), (be, end)]
            day_segments.extend(segments)
        # Two windows on the same day may overlap; the same hour must not be offered twice.
        for seg_start, seg_end in _merge_segments(day_segments):
            start_dt = datetime.combine(current_date, seg_start)
            end_dt = datetime.combine(current_date, seg_end)
            minutes = int((end_dt - start_dt).total_seconds() // 60)
            if minutes < MIN_SESSION_MINUTES:
                continue
            if any(_overlaps(start_dt, end_dt, b["start_datetime"], b["end_datetime"]) for b in unavailable_periods):
                continue
            slots.append({"date": current_date, "start": seg_start, "minutes": minutes})
    slots.sort(key=lambda s: (s["date"], s["start"]))
    return slots


def generate_timetable_from_availability(units, availability_windows, unavailable_periods=None,
                                          session_minutes=45, weeks=1, mastery_threshold=70.0):
    """Generate exact clock-time sessions from recurring availability.

    The placement stage is a greedy bin-packing/round-robin heuristic rather
    than an optimal mathematical solver. Topic demand comes from the existing
    fuzzy urgency engine; exact slots come from the user's declared windows.
    """
    slots = _expand_windows_to_slots(availability_windows, unavailable_periods, weeks)
    if not slots:
        return []

    today = local_today()
    demand = []
    for unit in units:
        days_to_exam = (unit["exam_date"] - today).days
        spw = compute_sessions_per_week(unit["mastery"], days_to_exam, unit["difficulty_level"], mastery_threshold)
        raw_sessions = max(1, round(spw * weeks)) if spw >= 0.5 else 0
        demand.append({"unit": unit, "remaining": raw_sessions, "priority_score": float(unit.get("priority_score", 0) or 0)})
    # V13: highest evidence-based priority gets first access to scarce time.
    demand.sort(key=lambda d: (-d["priority_score"], d["unit"].get("exam_date")))

    total_slot_minutes = sum(s["minutes"] for s in slots)
    raw_minutes = sum(d["remaining"] * session_minutes for d in demand)
    scale = total_slot_minutes / raw_minutes if raw_minutes > total_slot_minutes and raw_minutes else 1.0
    for d in demand:
        d["remaining"] = round(d["remaining"] * scale)
    # Preserve at least one session for a topic that had meaningful demand
    # when there is enough overall capacity for it.
    for d in demand:
        if d["remaining"] == 0 and raw_minutes <= total_slot_minutes and d["unit"]:
            d["remaining"] = 1

    demand = [d for d in demand if d["remaining"] > 0]
    entries = []
    cycle_index = 0
    for slot in slots:
        available = slot["minutes"]
        while available >= MIN_SESSION_MINUTES and demand:
            # Round-robin the demand list. Only rebuild/filter when an item
            # becomes exhausted; never reset cycle_index after a success.
            if cycle_index >= len(demand):
                cycle_index %= len(demand)
            # Skip units whose exam is on or before this slot's day: revising after
            # the exam is useless. If no unit is still eligible, the slot stays empty.
            eligible = None
            for step in range(len(demand)):
                j = (cycle_index + step) % len(demand)
                exam_day = demand[j]["unit"].get("exam_date")
                if exam_day is None or slot["date"] < exam_day:
                    eligible = j
                    break
            if eligible is None:
                break
            cycle_index = eligible
            chosen = demand[cycle_index]
            if chosen["remaining"] <= 0:
                demand.pop(cycle_index)
                if demand:
                    cycle_index %= len(demand)
                continue
            duration = min(session_minutes, available)
            if duration < MIN_SESSION_MINUTES:
                break
            unit = chosen["unit"]
            entries.append({
                "topic_id": unit["topic_id"],
                "scheduled_date": slot["date"],
                "scheduled_start_time": slot["start"],
                "duration_minutes": duration,
            })
            # Advance the clock inside a split slot. Since this is a time
            # slot, a split session starts immediately after the prior one.
            slot["start"] = (datetime.combine(slot["date"], slot["start"]) + timedelta(minutes=duration)).time()
            available -= duration
            chosen["remaining"] -= 1
            cycle_index += 1
            if chosen["remaining"] <= 0:
                # Remove only now; retain the advanced index so the next
                # surviving topic gets the next turn.
                demand.pop(cycle_index - 1)
                if demand:
                    cycle_index = (cycle_index - 1) % len(demand)
                else:
                    break
            elif demand:
                cycle_index %= len(demand)
    return entries
