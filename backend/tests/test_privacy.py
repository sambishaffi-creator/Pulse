"""Item 8: AI-use notice + opt-out (enforced), per-document deletion, account erasure, privacy policy."""
import os

import pytest

from app.extensions import db
from app.feature_models import Concept, ContentArtifact, QuestionProvenance
from app.models import DocumentUpload, Question, Semester, Topic, Unit, User
from app.services import ai_service, semantic_service as sem
from tests.conftest import auth_headers, make_user
from tests.test_erasure import _populated_student, folders  # noqa: F401  (fixture)
from tests.test_semantic import notebook, provider  # noqa: F401  (fixtures)
from tests.test_intelligence import build_academic


def test_policy_is_public_and_describes_every_ai_use(client):
    body = client.get("/api/privacy/policy").get_json()      # no login
    assert body["version"] and any("Opt out" in line for sec in body["sections"] for line in sec["body"])
    names = {f["feature"] for f in body["ai_use"]["features"]}
    assert {"AI question writing", "AI tutor / grounded copilot", "Meaning-based search (embeddings)"} <= names
    assert any("password" in x for x in body["ai_use"]["never_sent"])


def test_my_privacy_reports_state_and_toggle_persists(client, db, student_user):
    h = auth_headers(student_user)
    assert client.get("/api/privacy", headers=h).get_json()["ai_processing_opt_out"] is False
    assert client.put("/api/privacy/ai", json={"opt_out": "yes"}, headers=h).status_code == 400
    assert client.put("/api/privacy/ai", json={"opt_out": True}, headers=h).status_code == 200
    db.session.refresh(student_user)
    assert student_user.ai_processing_opt_out is True and client.get("/api/profile", headers=h).get_json()["user"]["ai_processing_opt_out"] is True


def test_opt_out_blocks_every_outbound_request_but_other_students_are_unaffected(app, client, db, provider, notebook):
    user = notebook["user"]
    other = make_user(db, email="other-ai@t.io")
    with app.test_request_context():
        from flask import g
        g.current_user = other
        assert ai_service.enabled() and sem.embed(["x"]) is not None            # normal student: AI works
        before = provider.embed_calls
        user.ai_processing_opt_out = True
        g.current_user = user
        assert not ai_service.enabled()
        assert sem.embed(["secret notes"]) is None and sem.judge_answer("q", "ref", "ans") is None
        assert provider.embed_calls == before and provider.judge_calls == 0   # nothing left the process
        assert "secret notes" not in provider.embedded_texts


def test_background_embedding_job_skips_opted_out_students(app, db, provider, notebook):
    notebook["user"].ai_processing_opt_out = True
    db.session.commit()
    from app.tasks import embed_new_fragments_task
    embed_new_fragments_task()
    assert provider.embed_calls == 0 and provider.embedded_texts == []
    notebook["user"].ai_processing_opt_out = False
    db.session.commit()
    embed_new_fragments_task()
    assert provider.embed_calls >= 1


def test_question_writer_falls_back_to_rules_for_opted_out_owner(app, db, provider, student_user):
    from app.tasks import _generate_candidates
    unit, (topic,) = build_academic(db, student_user)
    student_user.ai_processing_opt_out = True
    db.session.commit()
    text = "A primary key is a column that uniquely identifies every row in a table. " * 3 + \
           "Normalisation is the process of organising data to reduce redundancy and improve integrity."
    _, engine, _ = _generate_candidates(topic, text, text, {"headings": []}, set())
    assert engine != "ai" and provider.judge_calls == 0


# ---- per-document deletion -------------------------------------------------------------------
def _doc_with_children(db, topic, path):
    up = DocumentUpload(topic_id=topic.id, file_name="n.txt", stored_path=path, status="Completed")
    db.session.add(up); db.session.flush()
    art = ContentArtifact(document_upload_id=up.id, artifact_type="original", status="ORIGINAL")
    db.session.add(art); db.session.flush()
    q_only, q_shared = (Question(topic_id=topic.id, question_text=t, question_type="definition", correct_answer="a") for t in ("only?", "shared?"))
    db.session.add_all([q_only, q_shared]); db.session.flush()
    art2 = ContentArtifact(document_upload_id=up.id, artifact_type="structure", status="DERIVED")
    other_up = DocumentUpload(topic_id=topic.id, file_name="o.txt", stored_path="x", status="Completed")
    db.session.add_all([art2, other_up]); db.session.flush()
    other_art = ContentArtifact(document_upload_id=other_up.id, artifact_type="original", status="ORIGINAL")
    db.session.add(other_art); db.session.flush()
    db.session.add_all([QuestionProvenance(question_id=q_only.id, provenance_type="notes", artifact_id=art.id),
                        QuestionProvenance(question_id=q_shared.id, provenance_type="notes", artifact_id=art.id),
                        QuestionProvenance(question_id=q_shared.id, provenance_type="notes", artifact_id=other_art.id),
                        Concept(topic_id=topic.id, concept_key=f"section:{up.id}:1", title="C1"),
                        Concept(topic_id=topic.id, concept_key=f"section:{other_up.id}:1", title="Keep")])
    db.session.commit()
    return up, other_up, q_only, q_shared


def test_deleting_one_document_removes_its_file_concepts_and_only_its_own_questions(app, client, db, student_user, tmp_path):
    unit, (topic,) = build_academic(db, student_user)
    f = tmp_path / "n.txt"; f.write_bytes(b"notes")
    app.config["UPLOAD_FOLDER"] = str(tmp_path)
    up, other_up, q_only, q_shared = _doc_with_children(db, topic, str(f))
    r = client.delete(f"/api/privacy/documents/{up.id}", headers=auth_headers(student_user))
    assert r.status_code == 200 and r.get_json()["questions_removed"] == 1 and r.get_json()["concepts_removed"] == 1
    assert db.session.get(DocumentUpload, up.id) is None and db.session.get(DocumentUpload, other_up.id) is not None
    assert db.session.get(Question, q_only.id) is None and db.session.get(Question, q_shared.id) is not None
    assert not os.path.exists(str(f))
    assert [c.title for c in Concept.query.all()] == ["Keep"]


def test_cannot_delete_someone_elses_document(client, db, student_user):
    unit, (topic,) = build_academic(db, student_user)
    up = DocumentUpload(topic_id=topic.id, file_name="n.txt", stored_path="x", status="Completed")
    db.session.add(up); db.session.commit()
    intruder = make_user(db, email="intruder@t.io")
    assert client.delete(f"/api/privacy/documents/{up.id}", headers=auth_headers(intruder)).status_code == 404
    assert db.session.get(DocumentUpload, up.id) is not None


# ---- account erasure -------------------------------------------------------------------------
def _login(app, email="gone@t.io"):
    c = app.test_client()
    assert c.post("/api/auth/login", json={"email": email, "password": "Passw0rd1"}).status_code == 200
    return c, {"X-CSRF-Token": c.get_cookie("sp_csrf").value}


def test_student_can_erase_their_own_account_and_files(app, folders):
    uid, files = _populated_student(app, folders)
    c, h = _login(app)
    assert c.delete("/api/privacy/account", json={"password": "Passw0rd1"}, headers=h).status_code == 400        # no confirmation
    assert c.delete("/api/privacy/account", json={"password": "nope", "confirm": "DELETE MY ACCOUNT"}, headers=h).status_code == 403
    assert db.session.get(User, uid) is not None
    r = c.delete("/api/privacy/account", json={"password": "Passw0rd1", "confirm": "DELETE MY ACCOUNT"}, headers=h)
    assert r.status_code == 200
    assert db.session.get(User, uid) is None
    assert not os.path.exists(files["doc"]) and not os.path.exists(files["ava"]) and os.path.exists(files["outside"])
    assert c.post("/api/auth/login", json={"email": "gone@t.io", "password": "Passw0rd1"}).status_code in (401, 403, 404)


def test_student_with_payments_is_anonymised_not_kept_in_their_name(app, folders):
    uid, _ = _populated_student(app, folders, with_payment=True)
    c, h = _login(app)
    assert c.delete("/api/privacy/account", json={"password": "Passw0rd1", "confirm": "DELETE MY ACCOUNT"}, headers=h).status_code == 200
    u = db.session.get(User, uid)
    assert u is None or ("gone@t.io" not in u.email and u.name != "Gone Soon")
