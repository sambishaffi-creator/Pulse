"""Property-based tests: whatever availability and exams a student has, the generated
timetable must be physically possible and sensible."""
from datetime import datetime, time, timedelta

from hypothesis import HealthCheck, given, settings, strategies as st

from app.services.scheduler import MIN_SESSION_MINUTES, generate_timetable_from_availability
from app.utils.time_utils import local_today

SETTINGS = settings(max_examples=250, deadline=None, suppress_health_check=[HealthCheck.too_slow])

times = st.integers(min_value=6 * 60, max_value=22 * 60).map(lambda m: time(m // 60, m % 60))


@st.composite
def windows(draw):
    out = []
    for _ in range(draw(st.integers(1, 5))):
        a, b = sorted([draw(times), draw(times)])
        w = {"day_of_week": draw(st.integers(0, 6)), "start_time": a, "end_time": b}
        if draw(st.booleans()):
            c, d = sorted([draw(times), draw(times)])
            w["break_start_time"], w["break_end_time"] = c, d
        out.append(w)
    return out


@st.composite
def units(draw):
    today = local_today()
    out = []
    for i in range(draw(st.integers(1, 5))):
        out.append({"topic_id": i + 1, "mastery": draw(st.floats(0, 100)), "difficulty_level": draw(st.sampled_from(["Low", "Medium", "High"])),
                    "exam_date": today + timedelta(days=draw(st.integers(-3, 40))), "priority_score": draw(st.floats(0, 100))})
    return out


@st.composite
def blackouts(draw):
    today = local_today()
    out = []
    for _ in range(draw(st.integers(0, 3))):
        start = datetime.combine(today + timedelta(days=draw(st.integers(1, 14))), draw(times))
        out.append({"start_datetime": start, "end_datetime": start + timedelta(minutes=draw(st.integers(15, 600)))})
    return out


def _day_union(w, weekday):
    """Declared availability on a weekday as merged (start, end) segments, breaks removed."""
    segs = []
    for win in w:
        if win["day_of_week"] != weekday:
            continue
        bs, be = win.get("break_start_time"), win.get("break_end_time")
        if bs and be and win["start_time"] <= bs < be <= win["end_time"]:
            segs += [(win["start_time"], bs), (be, win["end_time"])]
        else:
            segs.append((win["start_time"], win["end_time"]))
    merged = []
    for a, b in sorted(x for x in segs if x[1] > x[0]):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def _inside(entry, start_dt, end_dt, w):
    return any(a <= start_dt.time() and end_dt.time() <= b for a, b in _day_union(w, entry["scheduled_date"].weekday()))


def _span(e):
    start = datetime.combine(e["scheduled_date"], e["scheduled_start_time"])
    return start, start + timedelta(minutes=e["duration_minutes"])


@SETTINGS
@given(units(), windows(), blackouts(), st.integers(20, 90), st.integers(1, 3))
def test_timetable_is_always_feasible(u, w, b, session_minutes, weeks):
    entries = generate_timetable_from_availability(u, w, b, session_minutes=session_minutes, weeks=weeks)
    exam = {x["topic_id"]: x["exam_date"] for x in u}
    spans = sorted((_span(e), e) for e in entries)
    for (s, e), entry in spans:
        assert MIN_SESSION_MINUTES <= entry["duration_minutes"] <= session_minutes
        assert entry["scheduled_date"] < exam[entry["topic_id"]], "a session was scheduled on or after its exam"
        assert entry["scheduled_date"] > local_today()
        assert not any(s < x["end_datetime"] and e > x["start_datetime"] for x in b), "session overlaps a blackout"
        assert _inside(entry, s, e, w), "session is outside the declared availability (or inside a break)"
    for (s1, e1), _ in zip(spans, range(len(spans))):
        pass
    for i in range(len(spans) - 1):
        (s1, e1), _ = spans[i]
        (s2, e2), _ = spans[i + 1]
        assert e1 <= s2, "two sessions overlap in time"


def test_exam_tomorrow_gets_no_sessions_after_it():
    today = local_today()
    unit = {"topic_id": 1, "mastery": 10, "difficulty_level": "High", "exam_date": today + timedelta(days=2), "priority_score": 90}
    every_day = [{"day_of_week": d, "start_time": time(9), "end_time": time(12)} for d in range(7)]
    entries = generate_timetable_from_availability([unit], every_day, [], weeks=1)
    assert entries and all(e["scheduled_date"] < unit["exam_date"] for e in entries)


def test_overlapping_windows_never_double_book():
    today = local_today()
    unit = {"topic_id": 1, "mastery": 10, "difficulty_level": "High", "exam_date": today + timedelta(days=30), "priority_score": 90}
    second = {"topic_id": 2, "mastery": 10, "difficulty_level": "High", "exam_date": today + timedelta(days=30), "priority_score": 80}
    overlapping = [{"day_of_week": d, "start_time": time(9), "end_time": time(11)} for d in range(7)] + \
                  [{"day_of_week": d, "start_time": time(10), "end_time": time(12)} for d in range(7)]
    entries = generate_timetable_from_availability([unit, second], overlapping, [], weeks=1)
    spans = sorted(_span(e) for e in entries)
    assert all(spans[i][1] <= spans[i + 1][0] for i in range(len(spans) - 1))
