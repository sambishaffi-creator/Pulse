"""Missed sessions are really recorded, risk can see them, and plans rebuild when they should (and only then)."""
import datetime as dt

import pytest

from app.models import AvailabilityWindow, ScheduleEntry
from app.services.session_reminders import process_all_pending, process_entries
from app.utils.time_utils import local_today
from tests.conftest import auth_headers
from tests.test_intelligence import build_academic


def _noon():
    """A fixed 'now' (midday today) so these tests behave the same at any real time of day."""
    return dt.datetime.combine(local_today(), dt.time(12, 0))


def _entry(db, user, topic, date, start, minutes=45, status="Pending", objective=None):
    e = ScheduleEntry(user_id=user.id, topic_id=topic.id, scheduled_date=date, scheduled_start_time=start,
                      duration_minutes=minutes, status=status, study_objective=objective)
    db.session.add(e); db.session.commit()
    return e


def test_a_session_is_missed_only_after_its_whole_window_has_passed(app, db, student_user):
    _, (t,) = build_academic(db, student_user)
    now = _noon()
    over = _entry(db, student_user, t, now.date(), (now - dt.timedelta(hours=2)).time(), minutes=30)
    running = _entry(db, student_user, t, now.date(), (now - dt.timedelta(minutes=10)).time(), minutes=45)   # started late, still inside its window
    yesterday = _entry(db, student_user, t, now.date() - dt.timedelta(days=1), None)
    later = _entry(db, student_user, t, now.date(), (now + dt.timedelta(hours=1)).time())
    missed, _ = process_entries([over, running, yesterday, later], now)
    assert missed == 2
    assert (over.status, yesterday.status) == ("Missed", "Missed")
    assert (running.status, later.status) == ("Pending", "Pending")


def test_missing_a_session_notifies_once_and_marks_the_user_for_replanning(app, db, student_user):
    _, (t,) = build_academic(db, student_user)
    e = _entry(db, student_user, t, local_today() - dt.timedelta(days=1), dt.time(9))
    users = set()
    assert process_entries([e], replan_users=users) == (1, 0) and users == {student_user.id}
    assert process_entries([e], replan_users=users) == (0, 0)                    # already Missed: no second notice


def test_the_risk_engine_now_sees_missed_sessions_that_the_job_recorded(client, app, db, student_user):
    _, (t,) = build_academic(db, student_user, mastery=60, exam_in_days=20)
    for i in range(3):
        _entry(db, student_user, t, local_today() - dt.timedelta(days=1 + (i % 2)), dt.time(8 + i))
    before = client.get("/api/intelligence/risk", headers=auth_headers(student_user)).get_json()["risk"][0]["factors"]["engagement"]
    stats = process_all_pending()
    assert stats["missed"] == 3 and ScheduleEntry.query.filter_by(status="Missed").count() == 3
    after = client.get("/api/intelligence/risk", headers=auth_headers(student_user)).get_json()["risk"][0]
    assert after["factors"]["engagement"] > before and any("missed" in r for r in after["reasons"])


def _availability(db, user):
    for d in range(7):
        db.session.add(AvailabilityWindow(user_id=user.id, day_of_week=d, start_time=dt.time(8), end_time=dt.time(12)))
    db.session.commit()


def test_a_missed_session_rebuilds_the_plan_and_keeps_the_missed_record(app, db, student_user):
    _, (t,) = build_academic(db, student_user, mastery=30, exam_in_days=20)
    _availability(db, student_user)
    stale = _entry(db, student_user, t, local_today() + dt.timedelta(days=3), dt.time(9), objective="STALE")
    _entry(db, student_user, t, local_today() - dt.timedelta(days=1), dt.time(9))
    stats = process_all_pending(_noon())
    assert stats["missed"] == 1 and stats["replanned"] == 1
    assert ScheduleEntry.query.filter_by(study_objective="STALE").count() == 0          # old pending plan replaced
    assert ScheduleEntry.query.filter_by(status="Missed").count() == 1                  # history kept
    assert ScheduleEntry.query.filter_by(status="Pending").count() > 0


def test_replanning_never_raises(app, db, student_user, monkeypatch):
    from app.services import session_reminders as sr
    import app.routes.schedule as sched
    monkeypatch.setattr(sched, "regenerate_schedule_for_user", lambda u: (_ for _ in ()).throw(RuntimeError("boom")))
    assert sr.replan_schedules({student_user.id}) == 0 and sr.replan_schedules(None) == 0


def test_changing_the_exam_date_rebuilds_the_plan_but_saving_the_same_date_does_not(client, app, db, student_user):
    unit, (t,) = build_academic(db, student_user, mastery=30, exam_in_days=20)
    _availability(db, student_user)
    _entry(db, student_user, t, local_today() + dt.timedelta(days=2), dt.time(9), objective="STALE")
    h = auth_headers(student_user)
    same = client.put(f"/api/units/{unit.id}", json={"exam_date": unit.exam_date.isoformat(), "unit_name": "Renamed"}, headers=h)
    assert same.status_code == 200 and ScheduleEntry.query.filter_by(study_objective="STALE").count() == 1
    moved = client.put(f"/api/units/{unit.id}", json={"exam_date": (unit.exam_date + dt.timedelta(days=5)).isoformat()}, headers=h)
    assert moved.status_code == 200 and ScheduleEntry.query.filter_by(study_objective="STALE").count() == 0
