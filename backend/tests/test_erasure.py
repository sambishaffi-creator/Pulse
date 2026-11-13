"""Removing an account removes everything personal, including stored files."""
import datetime as dt
import os
import warnings
import pytest
from sqlalchemy import text

from app.extensions import db
from app.models import (User, Role, Semester, Unit, Topic, PDFUpload, DocumentBackupArtifact, DocumentProcessingJob,
                        IssueReport, ReportLog, Payment, Subscription, SubscriptionPlan, Question)
from app.feature_models import EvidenceEvent, LearnerState
from app.utils.auth_utils import hash_password
from app.utils.time_utils import local_today


@pytest.fixture()
def folders(app, tmp_path):
    for key, name in (("UPLOAD_FOLDER", "up"), ("AVATAR_FOLDER", "av"), ("ISSUE_FOLDER", "is")):
        d = tmp_path / name; d.mkdir(); app.config[key] = str(d)
    return tmp_path


def _file(folder, name):
    p = os.path.join(folder, name); open(p, "wb").write(b"data"); return p


def _populated_student(app, folders, with_payment=False):
    u = User(name="Gone Soon", email="gone@t.io", password_hash=hash_password("Passw0rd1"), role=Role.STUDENT, email_verified=True,
             profile_picture="ava.jpg")
    db.session.add(u); db.session.flush()
    sem = Semester(user_id=u.id, semester_name="S", start_date=local_today(), end_date=local_today() + dt.timedelta(days=30))
    db.session.add(sem); db.session.flush()
    unit = Unit(semester_id=sem.id, unit_name="U", difficulty_level="Medium", exam_date=local_today() + dt.timedelta(days=9)); db.session.add(unit); db.session.flush()
    topic = Topic(unit_id=unit.id, topic_name="T"); db.session.add(topic); db.session.flush()
    db.session.add(Question(topic_id=topic.id, question_text="q?", question_type="definition", correct_answer="a", difficulty_level="Medium"))
    files = {"doc": _file(app.config["UPLOAD_FOLDER"], "d.pdf"), "art": _file(app.config["UPLOAD_FOLDER"], "a.json"),
             "shot": _file(app.config["ISSUE_FOLDER"], "s.png"), "rep": _file(app.config["UPLOAD_FOLDER"], "r.pdf"),
             "ava": _file(app.config["AVATAR_FOLDER"], "ava.jpg"), "outside": _file(str(folders), "secret.txt")}
    up = PDFUpload(topic_id=topic.id, file_name="d.pdf", stored_path=files["doc"], status="Completed"); db.session.add(up); db.session.flush()
    db.session.add_all([
        DocumentBackupArtifact(document_id=up.id, artifact_type="original", storage_reference=files["art"], sha256="0" * 64, size_bytes=1),
        DocumentProcessingJob(document_id=up.id),
        IssueReport(user_id=u.id, description="bug", screenshot_reference=files["shot"]),
        IssueReport(user_id=u.id, description="odd", screenshot_reference=files["outside"]),   # points outside storage: must survive
        ReportLog(user_id=u.id, report_type="pdf", file_path=files["rep"]),
        EvidenceEvent(user_id=u.id, topic_id=topic.id, unit_id=unit.id, event_type="reflection", source_type="student"),
        LearnerState(user_id=u.id, topic_id=topic.id, mastery_estimate=50)])
    if with_payment:
        plan = SubscriptionPlan(name="P", price_kes=100, duration_days=30, is_active=True); db.session.add(plan); db.session.flush()
        sub = Subscription(user_id=u.id, plan_id=plan.id, status="active"); db.session.add(sub); db.session.flush()
        db.session.add(Payment(user_id=u.id, subscription_id=sub.id, amount_kes=100, phone_number="254700000000", status="success", checkout_request_id="x"))
    db.session.commit()
    return u.id, files


def _remover(app):
    root = User(name="Root", email="root-er@t.io", password_hash=hash_password("Passw0rd1"), role=Role.SUPERADMIN, email_verified=True)
    db.session.add(root); db.session.commit()
    c = app.test_client(); assert c.post("/api/auth/login", json={"email": "root-er@t.io", "password": "Passw0rd1"}).status_code == 200
    return c, {"X-CSRF-Token": c.get_cookie("sp_csrf").value}


def _rows_pointing_at(uid):
    out = {}
    users_t = User.__table__
    for t in db.metadata.sorted_tables:
        if t is users_t: continue
        for c in t.columns:
            if any(fk.column.table is users_t for fk in c.foreign_keys):
                n = db.session.execute(text(f'select count(*) from "{t.name}" where "{c.name}" = :u'), {"u": uid}).scalar()
                if n: out[f"{t.name}.{c.name}"] = n
    return out


def test_hard_delete_removes_every_personal_row_and_file(app, folders):
    uid, files = _populated_student(app, folders)
    assert _rows_pointing_at(uid)                                    # sanity: there is data to remove
    c, h = _remover(app)
    with warnings.catch_warnings():
        warnings.simplefilter("error")                              # no SQLAlchemy "0 rows matched" noise either
        assert c.delete(f"/api/superadmin/users/{uid}", headers=h).status_code == 200
    db.session.expire_all()
    assert db.session.get(User, uid) is None and _rows_pointing_at(uid) == {}
    for key in ("doc", "art", "shot", "rep", "ava"):
        assert not os.path.exists(files[key]), key
    assert os.path.exists(files["outside"])                          # never deletes outside the storage folders


def test_user_with_payments_is_anonymised_but_leaves_no_personal_data(app, folders):
    uid, files = _populated_student(app, folders, with_payment=True)
    c, h = _remover(app)
    assert c.delete(f"/api/superadmin/users/{uid}", headers=h).status_code == 200
    db.session.expire_all()
    user = db.session.get(User, uid)
    assert user.email == f"deleted-{uid}@invalid.local" and user.name == "Deleted user" and not user.is_active
    assert set(_rows_pointing_at(uid)) == {"payments.user_id", "subscriptions.user_id"}      # only financial records remain
    assert not os.path.exists(files["doc"]) and not os.path.exists(files["ava"])


def test_deleting_a_topic_or_semester_also_deletes_its_uploaded_files(app, folders):
    uid, files = _populated_student(app, folders)
    c = app.test_client(); assert c.post("/api/auth/login", json={"email": "gone@t.io", "password": "Passw0rd1"}).status_code == 200
    h = {"X-CSRF-Token": c.get_cookie("sp_csrf").value}
    sem = Semester.query.filter_by(user_id=uid).first()
    assert c.delete(f"/api/semesters/{sem.id}", headers=h).status_code in (200, 204)
    assert not os.path.exists(files["doc"]) and not os.path.exists(files["art"])


def test_admin_removing_an_upload_deletes_the_file_but_a_rollback_keeps_it(app, folders):
    uid, files = _populated_student(app, folders)
    up = PDFUpload.query.first()
    db.session.delete(up); db.session.flush(); db.session.rollback()          # failed transaction
    assert os.path.exists(files["doc"])
    db.session.delete(PDFUpload.query.first()); db.session.commit()            # successful one
    assert not os.path.exists(files["doc"]) and not os.path.exists(files["art"])
