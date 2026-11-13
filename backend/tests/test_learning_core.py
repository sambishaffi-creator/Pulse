"""Layer-1 learning intelligence: pure algorithm tests (no database, no AI, no network)."""
import math
from datetime import date, timedelta

import pytest

from app.services import learning_core as lc
from app.services.scheduler import compute_sessions_per_week

TODAY = date(2026, 11, 10)


# ---------------------------------------------------------------- DWRM + RAM
def ev(score, age=1, q=10):
    return {"score": score, "questions": q, "age_days": age}


def test_mastery_without_evidence_uses_fallback_and_is_maximally_uncertain():
    m = lc.estimate_mastery([], fallback=42)
    assert m["mastery"] == 42 and m["uncertainty"] == 1.0 and not m["has_evidence"]


def test_recent_results_count_more_than_old_ones():
    # evidence is newest-first: same three scores, opposite order
    improving = lc.estimate_mastery([ev(80), ev(50), ev(20)])      # newest is the best
    declining = lc.estimate_mastery([ev(20), ev(50), ev(80)])      # newest is the worst
    assert improving["raw_mastery"] > declining["raw_mastery"]
    assert improving["trend"] > 0 > declining["trend"]


def test_small_quizzes_are_trusted_less_than_large_ones():
    # a lucky 2-question 100% must not outweigh a solid 10-question 50%
    m = lc.estimate_mastery([ev(100, q=2), ev(50, q=10)])
    assert m["raw_mastery"] < 75


def test_difficulty_weighting_rewards_hard_questions():
    all_hard_right_easy_wrong = [(1, "High"), (1, "High"), (0, "Low"), (0, "Low")]
    all_easy_right_hard_wrong = [(0, "High"), (0, "High"), (1, "Low"), (1, "Low")]
    a = lc.difficulty_adjusted_score(all_hard_right_easy_wrong)
    b = lc.difficulty_adjusted_score(all_easy_right_hard_wrong)
    assert a > 50 > b                      # both are 50% raw; difficulty separates them
    assert lc.difficulty_adjusted_score([]) is None


def test_partial_credit_is_preserved_in_difficulty_adjustment():
    assert lc.difficulty_adjusted_score([(0.6, "Medium"), (0.6, "Medium")]) == pytest.approx(60)


def test_forgetting_lowers_mastery_but_never_below_the_cap():
    fresh = lc.estimate_mastery([ev(80, age=0)])
    stale = lc.estimate_mastery([ev(80, age=60)])
    ancient = lc.estimate_mastery([ev(80, age=3650)])
    assert fresh["mastery"] > stale["mastery"] > ancient["mastery"]
    assert ancient["mastery"] == pytest.approx(80 * (1 - lc.FORGETTING_LOSS_CAP), abs=0.5)


def test_repeated_success_slows_forgetting():
    one = lc.retention_factor(14, successes=0)[0]
    many = lc.retention_factor(14, successes=6)[0]
    assert many > one


def test_more_evidence_narrows_the_interval():
    few = lc.estimate_mastery([ev(60), ev(55)])
    many = lc.estimate_mastery([ev(60), ev(58), ev(62), ev(57), ev(61), ev(59)])
    assert (many["ci_high"] - many["ci_low"]) < (few["ci_high"] - few["ci_low"])
    assert many["uncertainty"] < few["uncertainty"]


# ---------------------------------------------------------------- GPDW
def units(m1, m2, days=20):
    return [{"name": "A", "mastery": m1, "exam_date": TODAY + timedelta(days=days), "difficulty_level": "Medium"},
            {"name": "B", "mastery": m2, "exam_date": TODAY + timedelta(days=days), "difficulty_level": "Medium"}]


def test_supervisor_example_30_vs_5_percent_now_gets_different_time():
    """The fuzzy engine alone saturates: both units are 'fully weak' and get the same urgency."""
    assert compute_sessions_per_week(30, 20, "Medium", 70) == compute_sessions_per_week(5, 20, "Medium", 70)
    a, b = lc.allocate_demand(units(30, 5), compute_sessions_per_week, TODAY)
    assert b["weekly_sessions"] > a["weekly_sessions"]
    assert b["share"] > a["share"] and a["share"] + b["share"] == pytest.approx(1.0, abs=1e-3)
    assert a["fuzzy_sessions"] == b["fuzzy_sessions"]          # same fuzzy urgency, different gap weight
    assert a["gap_weight"] == pytest.approx(0.4 + 1.2 * (40 / 70), abs=1e-3)


def test_gap_weight_is_monotone_and_bounded():
    ws = [lc.gap_weight(m)[0] for m in range(0, 101, 5)]
    assert all(x >= y for x, y in zip(ws, ws[1:]))
    assert ws[0] == pytest.approx(1.6) and ws[-1] == pytest.approx(0.4)


def test_slot_explanation_contains_the_real_numbers():
    row = lc.allocate_demand(units(30, 5), compute_sessions_per_week, TODAY)[1]
    text = lc.explain_slot(row, priority_score=71, rank=1, total_units=2)
    assert "5%" in text and "gap weight 1.51" in text and "priority score 71" in text and "20 day" in text


# ---------------------------------------------------------------- LR-SGP + ESB
def test_learning_rate_uses_students_own_history():
    fast = lc.estimate_learning_rate([(30, 70, 120)] * 4)
    slow = lc.estimate_learning_rate([(30, 32, 300)] * 4)
    assert fast["k"] > lc.PRIOR_LEARNING_RATE > slow["k"]
    assert fast["personalised"] and fast["n_observations"] == 4


def test_no_history_falls_back_to_the_prior():
    r = lc.estimate_learning_rate([])
    assert r["k"] == lc.PRIOR_LEARNING_RATE and not r["personalised"] and r["uncertainty"] == 1.0


def test_unmeasurable_intervals_are_ignored():
    assert lc.learning_rate_observation(98, 99, 100) is None      # almost no gap left
    assert lc.learning_rate_observation(40, 60, 2) is None        # hardly any study time


def test_more_study_time_is_not_enough_if_the_student_is_not_learning():
    """The supervisor's point 3: time is not understanding."""
    learner = lc.estimate_learning_rate([(30, 60, 120)] * 4)
    non_learner = lc.estimate_learning_rate([(40, 38, 300), (38, 40, 300), (40, 39, 300), (39, 40, 300)])
    a = lc.project_readiness([30, 10], 600, learner, 0.9)["expected"]
    b = lc.project_readiness([30, 10], 600, non_learner, 0.9)["expected"]
    assert a > b + 8


def test_skipping_sessions_lowers_the_projection():
    r = lc.estimate_learning_rate([])
    assert lc.project_readiness([30], 300, r, 1.0)["expected"] > lc.project_readiness([30], 300, r, 0.3)["expected"]


def test_band_is_ordered_and_narrows_with_evidence():
    few = lc.estimate_learning_rate([(30, 50, 100)])
    many = lc.estimate_learning_rate([(30, 50, 100)] * 12)
    pf = lc.project_readiness([30, 40], 400, few, 0.8)
    pm = lc.project_readiness([30, 40], 400, many, 0.8)
    assert pf["low"] <= pf["expected"] <= pf["high"]
    assert (pm["high"] - pm["low"]) < (pf["high"] - pf["low"])


def test_no_study_forecast_shows_forgetting_until_the_exam():
    r = lc.estimate_learning_rate([])
    p = lc.project_readiness([60, 60], 0, r, 1.0, stabilities=[10, 10], ages_days=[2, 2], days_to_exam=30)
    assert p["no_study_forecast"] < 60 and p["expected"] == pytest.approx(60, abs=0.01)


def test_zero_minutes_changes_nothing_and_target_search_is_monotone():
    r = lc.estimate_learning_rate([])
    assert lc.project_readiness([20, 50], 0, r, 1.0)["expected"] == pytest.approx(35, abs=0.01)
    assert lc.minutes_needed([20, 50], 30, r, 1.0) < lc.minutes_needed([20, 50], 50, r, 1.0)
    assert lc.minutes_needed([80, 90], 70, r, 1.0) == 0


# ---------------------------------------------------------------- MSRI
def base_signals(**over):
    s = {"mean_mastery": 80, "topic_priorities": [20], "days_to_exam": 90, "pending_minutes": 60,
         "daily_capacity_minutes": 120, "missed": 0, "completed": 6, "days_since_activity": 1,
         "topics_total": 4, "topics_assessed": 4, "confidence_bias": 0}
    s.update(over)
    return s


def test_strong_student_far_from_exam_is_low_risk():
    assert lc.compute_risk_index(base_signals())["level"] == "low"


def test_weak_student_close_to_exam_is_high_risk():
    r = lc.compute_risk_index(base_signals(mean_mastery=20, days_to_exam=3, topic_priorities=[80]))
    assert r["level"] == "high" and r["factors"]["exam_pressure"] > 70


def test_same_weakness_is_more_dangerous_when_the_exam_is_near():
    far = lc.compute_risk_index(base_signals(mean_mastery=35, days_to_exam=80))["score"]
    near = lc.compute_risk_index(base_signals(mean_mastery=35, days_to_exam=5))["score"]
    assert near > far


def test_extra_indicators_raise_risk_beyond_mastery_and_dates():
    calm = lc.compute_risk_index(base_signals(mean_mastery=60, days_to_exam=20))
    troubled = lc.compute_risk_index(base_signals(mean_mastery=60, days_to_exam=20, missed=5, completed=1,
                                                  days_since_activity=12, avg_seconds_per_question=4, recent_accuracy=40,
                                                  confidence_bias=35, topics_assessed=1, pending_minutes=2500))
    assert troubled["score"] > calm["score"] + 15
    assert any("very quickly" in x for x in troubled["reasons"]) and any("Confidence" in x for x in troubled["reasons"])


def test_risk_weights_sum_to_one_and_score_is_bounded():
    assert sum(lc.RISK_WEIGHTS.values()) == pytest.approx(1.0)
    worst = lc.compute_risk_index(base_signals(mean_mastery=0, days_to_exam=0, topic_priorities=[100], missed=9, completed=0,
                                               days_since_activity=None, topics_assessed=0, avg_seconds_per_question=1,
                                               recent_accuracy=0, confidence_bias=90, pending_minutes=99999))
    assert 0 <= worst["score"] <= 100 and worst["level"] == "high"


# ---------------------------------------------------------------- YJTC
def test_threshold_calibration_recovers_the_true_cut():
    pairs = [(m, 70 if m >= 62 else 35) for m in range(30, 96, 3)]
    best = lc.calibrate_threshold(pairs)
    assert 60 <= best["threshold"] <= 64 and best["j"] == pytest.approx(1.0)


def test_threshold_calibration_refuses_tiny_or_one_sided_samples():
    assert lc.calibrate_threshold([(50, 60)] * 5) is None
    assert lc.calibrate_threshold([(m, 80) for m in range(40, 80, 3)]) is None


def test_pearson():
    assert lc.pearson([1, 2, 3, 4], [2, 4, 6, 8]) == pytest.approx(1.0)
    assert lc.pearson([1, 1, 1], [1, 2, 3]) is None
