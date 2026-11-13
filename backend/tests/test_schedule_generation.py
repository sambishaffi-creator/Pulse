"""Regression tests: schedule generation used to raise NameError ('units' was
discarded by `entries, _ = _build_entries(user)` and then referenced), so the
core "generate my timetable" feature returned HTTP 500 for every student who
had at least one topic."""
import importlib

from app.models import ScheduleEntry
from tests.conftest import auth_headers
from tests.test_intelligence import build_academic


def test_generate_schedule_creates_entries(client, db, student_user, monkeypatch):
    # Keep the test hermetic: no LLM calls.
    monkeypatch.setattr("app.routes.schedule.session_environment", lambda *a, **k: None, raising=False)
    build_academic(db, student_user, topics=("Algebra", "Geometry"), mastery=30, exam_in_days=14)
    resp = client.post("/api/schedule/generate", headers=auth_headers(student_user))
    assert resp.status_code in (200, 201), resp.get_data(as_text=True)
    assert ScheduleEntry.query.filter_by(user_id=student_user.id).count() > 0


def test_generate_schedule_with_no_topics_is_not_a_server_error(client, student_user):
    resp = client.post("/api/schedule/generate", headers=auth_headers(student_user))
    assert resp.status_code < 500


def test_regeneration_replaces_pending_entries(client, db, student_user, monkeypatch):
    monkeypatch.setattr("app.routes.schedule.session_environment", lambda *a, **k: None, raising=False)
    build_academic(db, student_user, topics=("Algebra",), mastery=30, exam_in_days=14)
    h = auth_headers(student_user)
    assert client.post("/api/schedule/generate", headers=h).status_code < 300
    entries = ScheduleEntry.query.filter_by(user_id=student_user.id).all()
    assert entries
    for e in entries:
        e.study_objective = "STALE"
    db.session.commit()
    assert client.post("/api/schedule/generate", headers=h).status_code < 300
    now = ScheduleEntry.query.filter_by(user_id=student_user.id, status="Pending").all()
    assert now and all(e.study_objective != "STALE" for e in now)


def test_task_module_imports_feature_models():
    """tasks.py used SourceFragment / AIReviewItem without importing them."""
    import inspect
    from app import tasks
    src = inspect.getsource(tasks.process_pdf_upload_task)
    assert "from app.feature_models import SourceFragment, AIReviewItem" in src
    importlib.import_module("app.feature_models")


def test_celery_tasks_run_inside_app_context(app):
    """Regression: `import app.tasks` inside configure_celery() shadowed the
    Flask instance with the package, so every task call raised
    AttributeError("module 'app' has no attribute 'app_context'")."""
    from app.services.email_service import cleanup_email_data
    assert cleanup_email_data.delay().get() == {"cleaned": True}


def test_generated_schedule_can_be_listed_without_crashing(client, db, student_user, monkeypatch):
    """Regression: ScheduleEntry.as_dict() (and routes/schedule.py) read
    self.allocated_section as a relationship object, but only the raw
    allocated_section_id FK column was declared - GET /api/schedule crashed
    with AttributeError on every entry, allocated section or not."""
    monkeypatch.setattr("app.routes.schedule.session_environment", lambda *a, **k: None, raising=False)
    build_academic(db, student_user, topics=("Algebra", "Geometry"), mastery=30, exam_in_days=14)
    h = auth_headers(student_user)
    assert client.post("/api/schedule/generate", headers=h).status_code < 300
    resp = client.get("/api/schedule", headers=h)
    assert resp.status_code == 200
    body = resp.get_json()["schedule"]
    assert body
    for entry in body:
        assert "allocated_section_title" in entry  # exercises the relationship, not just the FK id
