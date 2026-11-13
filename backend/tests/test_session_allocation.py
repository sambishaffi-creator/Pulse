"""Whole-session allocation (largest remainder) - guards the 'both topics rounded to 4' defect."""
from datetime import date, time, timedelta

import pytest

from app.services.scheduler import _allocate_sessions, compute_sessions_per_week, generate_timetable_from_availability
from app.utils.time_utils import local_today


def demand(*fractions, prio=None):
    return [{"fractional": f, "remaining": 0, "unit": {}, "priority_score": (prio or [0] * len(fractions))[i]} for i, f in enumerate(fractions)]


def counts(d):
    return [x["remaining"] for x in d]


def test_unequal_demand_stays_unequal_when_everything_fits():
    d = demand(3.8, 5.3)
    assert _allocate_sessions(d, 28) == 1.0 and counts(d) == [4, 5]          # old code gave 4 and 4 under some capacities


def test_mid_capacity_keeps_the_true_proportion():
    d = demand(3.8, 5.3)
    scale = _allocate_sessions(d, 8)
    assert counts(d) == [3, 5] and sum(counts(d)) == 8 and scale == pytest.approx(8 / 9.1)   # double rounding gave 4 and 4


def test_total_never_exceeds_capacity_and_is_exactly_the_target():
    for cap in range(1, 20):
        d = demand(3.8, 5.3, 1.2)
        _allocate_sessions(d, cap)
        assert sum(counts(d)) <= cap
        assert sum(counts(d)) == min(round(10.3), cap)


def test_ties_go_to_the_higher_priority_topic():
    d = demand(2.5, 2.5, prio=[10, 90])      # the list is already sorted by priority in the scheduler; index order = priority order
    _allocate_sessions(d, 5)
    assert counts(d) == [3, 2]


def test_a_topic_with_meaningful_demand_keeps_at_least_one_session_when_there_is_room():
    d = demand(8.0, 0.6)
    _allocate_sessions(d, 20)
    assert counts(d)[1] >= 1


def test_no_demand_is_not_an_error():
    d = demand(0.0, 0.0)
    assert _allocate_sessions(d, 10) == 1.0 and counts(d) == [0, 0]


def _topics(m1, m2):
    t = local_today()
    return [{"topic_id": 1, "topic_name": "A", "mastery": m1, "exam_date": t + timedelta(days=20), "difficulty_level": "Medium"},
            {"topic_id": 2, "topic_name": "B", "mastery": m2, "exam_date": t + timedelta(days=20), "difficulty_level": "Medium"}]


def _minutes(entries):
    out = {}
    for e in entries:
        out[e["topic_id"]] = out.get(e["topic_id"], 0) + e["duration_minutes"]
    return out


def test_end_to_end_the_5_percent_topic_gets_more_time_than_the_30_percent_topic():
    windows = [{"day_of_week": d, "start_time": time(18), "end_time": time(21)} for d in range(7)]
    m = _minutes(generate_timetable_from_availability(_topics(30, 5), windows, session_minutes=45, weeks=1))
    assert m[2] > m[1]


def test_rationale_states_the_sessions_actually_planned_and_admits_rounding_when_time_is_short():
    windows = [{"day_of_week": d, "start_time": time(18), "end_time": time(19, 30)} for d in (0, 2, 4)]
    entries = generate_timetable_from_availability(_topics(30, 5), windows, session_minutes=45, weeks=1)
    text = entries[0]["rationale"]["text"]
    assert "Planned:" in text and "scaled to" in text and "whole sessions" in text
    assert sum(1 for _ in entries) == 6
