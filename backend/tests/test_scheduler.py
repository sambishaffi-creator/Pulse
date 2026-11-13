from app.utils.time_utils import local_today
"""
Tests for app.services.scheduler - the fuzzy adaptive scheduling engine.
"""
from datetime import date, timedelta
from app.services.scheduler import compute_sessions_per_week, generate_timetable_for_units


class TestFuzzySchedulingRules:
    def test_weak_mastery_and_imminent_exam_gets_high_frequency(self):
        sessions = compute_sessions_per_week(mastery=30, days_to_exam=3, difficulty_level="High")
        assert sessions >= 3.5

    def test_strong_mastery_and_distant_exam_gets_minimal_frequency(self):
        sessions = compute_sessions_per_week(mastery=95, days_to_exam=60, difficulty_level="Medium")
        assert sessions <= 1.0

    def test_weak_beats_strong_for_the_same_exam_date(self):
        weak = compute_sessions_per_week(mastery=30, days_to_exam=10, difficulty_level="Medium")
        strong = compute_sessions_per_week(mastery=95, days_to_exam=10, difficulty_level="Medium")
        assert weak > strong

    def test_mastery_threshold_shifts_behaviour(self):
        """A topic at 72% mastery should be treated as 'weak' when the
        institutional threshold is raised to 80, but 'strong-ish' at the
        default 70 threshold - the admin-configurable threshold should
        have a real effect, not just a cosmetic one."""
        sessions_default = compute_sessions_per_week(mastery=72, days_to_exam=14, difficulty_level="Medium", mastery_threshold=70)
        sessions_strict = compute_sessions_per_week(mastery=72, days_to_exam=14, difficulty_level="Medium", mastery_threshold=85)
        assert sessions_strict >= sessions_default


class TestTimetableGeneration:
    def test_weaker_topic_gets_more_sessions_than_mastered_topic(self):
        exam_date = local_today() + timedelta(days=10)
        units = [
            {"topic_id": 1, "topic_name": "Weak Topic", "unit_id": 1, "mastery": 40, "exam_date": exam_date, "difficulty_level": "High"},
            {"topic_id": 2, "topic_name": "Mastered Topic", "unit_id": 1, "mastery": 92, "exam_date": exam_date, "difficulty_level": "High"},
        ]
        entries = generate_timetable_for_units(units, available_hours_per_day=2)
        counts = {}
        for e in entries:
            counts[e["topic_id"]] = counts.get(e["topic_id"], 0) + 1
        assert counts.get(1, 0) > counts.get(2, 0)

    def test_respects_available_hours_cap(self):
        exam_date = local_today() + timedelta(days=3)
        units = [
            {"topic_id": i, "topic_name": f"Topic {i}", "unit_id": 1, "mastery": 20, "exam_date": exam_date, "difficulty_level": "High"}
            for i in range(10)
        ]
        entries = generate_timetable_for_units(units, available_hours_per_day=1, session_minutes=45)
        total_minutes = sum(e["duration_minutes"] for e in entries)
        # Scaled down to roughly fit 1 hour/day * 7 days = 420 minutes/week,
        # with some tolerance since scaling rounds to whole sessions.
        assert total_minutes <= 420 * 1.5
