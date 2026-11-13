from app.utils.time_utils import local_today
"""Endpoint tests for routes/intelligence.py and the models in
app/feature_models.py. These exercise the reconstructed models end to end
(create -> query -> serialise), authorisation boundaries, input validation
(bad input must be a 400, never a 500), the ICS export, and the fixed query
count of the institution dashboard."""
from datetime import date, time, timedelta

import pytest
from sqlalchemy import event

from app.feature_models import (
    AcademicGoal,
    AIReviewItem,
    KnowledgeNode,
    ReviewItem,
    SourceFragment,
)
from app.models import DocumentUpload, Question, Role, ScheduleEntry, Semester, Topic, Unit
from tests.conftest import auth_headers, make_user


def build_academic(db, user, topics=("Algebra",), exam_in_days=10, mastery=40, unit_name="Maths"):
    semester = Semester(
        user_id=user.id, semester_name="S1", start_date=local_today() - timedelta(days=30),
        end_date=local_today() + timedelta(days=60),
    )
    db.session.add(semester)
    db.session.flush()
    unit = Unit(semester_id=semester.id, unit_name=unit_name, exam_date=local_today() + timedelta(days=exam_in_days))
    db.session.add(unit)
    db.session.flush()
    rows = []
    for name in topics:
        topic = Topic(unit_id=unit.id, topic_name=name, mastery_score=mastery)
        db.session.add(topic)
        rows.append(topic)
    db.session.commit()
    return unit, rows


def add_questions(db, topic, n):
    for i in range(n):
        db.session.add(Question(
            topic_id=topic.id, question_text=f"Q{i}?", question_type="recall", correct_answer="A", quality_score=0.5,
        ))
    db.session.commit()


@pytest.fixture()
def other_student(db):
    return make_user(db, email="other@example.com", role=Role.STUDENT)


class TestOverviewAndRisk:
    def test_overview_empty_account(self, client, student_user):
        resp = client.get("/api/intelligence/overview", headers=auth_headers(student_user))
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["risk"] == [] and body["reviews_due"] == 0
        assert body["productivity"]["focus_minutes"] == 0

    def test_overview_scores_risk_and_snapshots_once(self, client, db, student_user):
        build_academic(db, student_user, mastery=30, exam_in_days=5)
        first = client.get("/api/intelligence/overview", headers=auth_headers(student_user)).get_json()
        assert first["risk"][0]["level"] == "high"
        assert any("Low mastery" in r for r in first["risk"][0]["reasons"])
        assert first["risk"][0]["algorithm"] == "MSRI" and set(first["risk"][0]["factors"]) >= {"mastery_gap", "exam_pressure"}
        client.get("/api/intelligence/overview", headers=auth_headers(student_user))
        from app.feature_models import RiskSnapshot
        # Snapshots are throttled to one per hour per unit.
        assert RiskSnapshot.query.filter_by(user_id=student_user.id).count() == 1

    def test_risk_endpoint(self, client, db, student_user):
        build_academic(db, student_user, mastery=90, exam_in_days=100)
        db.session.add(ScheduleEntry(user_id=student_user.id, topic_id=1, scheduled_date=local_today(),
                                     duration_minutes=30, status="Pending"))
        db.session.commit()
        body = client.get("/api/intelligence/risk", headers=auth_headers(student_user)).get_json()
        assert body["risk"][0]["level"] == "low"

    def test_requires_authentication(self, client):
        assert client.get("/api/intelligence/overview").status_code == 401


class TestGoals:
    def test_create_list_update(self, client, student_user):
        h = auth_headers(student_user)
        resp = client.post("/api/intelligence/goals", headers=h, json={"title": "Ace it", "target_value": 80})
        assert resp.status_code == 201
        goals = client.get("/api/intelligence/goals", headers=h).get_json()["goals"]
        assert goals[0]["title"] == "Ace it" and goals[0]["target_value"] == 80
        gid = goals[0]["id"]
        assert client.patch(f"/api/intelligence/goals/{gid}", headers=h, json={"status": "completed"}).status_code == 200

    @pytest.mark.parametrize("payload", [
        {"target_value": "abc"},
        {"target_value": "nan"},
        {"due_date": "not-a-date"},
        {"unit_id": "xyz"},
    ])
    def test_bad_input_is_400_not_500(self, client, student_user, payload):
        resp = client.post("/api/intelligence/goals", headers=auth_headers(student_user), json=payload)
        assert resp.status_code == 400

    def test_cannot_attach_goal_to_someone_elses_unit(self, client, db, student_user, other_student):
        unit, _ = build_academic(db, other_student)
        resp = client.post("/api/intelligence/goals", headers=auth_headers(student_user), json={"unit_id": unit.id})
        assert resp.status_code == 404

    def test_cannot_modify_someone_elses_goal(self, client, db, student_user, other_student):
        goal = AcademicGoal(user_id=other_student.id, title="theirs")
        db.session.add(goal)
        db.session.commit()
        resp = client.patch(f"/api/intelligence/goals/{goal.id}", headers=auth_headers(student_user),
                            json={"status": "completed"})
        assert resp.status_code == 404

    def test_invalid_status_rejected(self, client, db, student_user):
        goal = AcademicGoal(user_id=student_user.id, title="mine")
        db.session.add(goal)
        db.session.commit()
        resp = client.patch(f"/api/intelligence/goals/{goal.id}", headers=auth_headers(student_user),
                            json={"status": "whatever"})
        assert resp.status_code == 400


class TestSpacedRepetition:
    def test_review_progression(self, client, db, student_user):
        _, (topic,) = build_academic(db, student_user)
        h = auth_headers(student_user)
        first = client.post("/api/intelligence/reviews", headers=h, json={"topic_id": topic.id, "score": 90})
        assert first.status_code == 200
        item = ReviewItem.query.filter_by(user_id=student_user.id, topic_id=topic.id).one()
        assert item.repetitions == 1 and item.ease > 2.5 and item.interval_days >= 2
        client.post("/api/intelligence/reviews", headers=h, json={"topic_id": topic.id, "score": 20})
        db.session.refresh(item)
        assert item.interval_days == 1 and item.repetitions == 2
        listed = client.get("/api/intelligence/reviews", headers=h).get_json()["reviews"]
        assert listed[0]["topic_name"] == "Algebra"

    def test_bad_and_foreign_topics(self, client, db, student_user, other_student):
        _, (theirs,) = build_academic(db, other_student)
        h = auth_headers(student_user)
        assert client.post("/api/intelligence/reviews", headers=h, json={"topic_id": "x"}).status_code == 400
        assert client.post("/api/intelligence/reviews", headers=h, json={}).status_code == 400
        assert client.post("/api/intelligence/reviews", headers=h, json={"topic_id": theirs.id}).status_code == 404
        assert client.post("/api/intelligence/reviews", headers=h, json={"topic_id": 99999}).status_code == 404

    def test_reviews_list_uses_constant_queries(self, client, db, student_user):
        _, topics = build_academic(db, student_user, topics=[f"T{i}" for i in range(15)])
        for t in topics:
            db.session.add(ReviewItem(user_id=student_user.id, topic_id=t.id))
        db.session.commit()
        statements = []

        def count(conn, cursor, statement, *a):
            statements.append(statement)

        event.listen(db.engine, "before_cursor_execute", count)
        try:
            resp = client.get("/api/intelligence/reviews", headers=auth_headers(student_user))
        finally:
            event.remove(db.engine, "before_cursor_execute", count)
        assert resp.status_code == 200 and len(resp.get_json()["reviews"]) == 15
        selects_on_topics = [s for s in statements if "FROM topics" in s and "review_items" not in s]
        assert selects_on_topics == []  # topic names come from the joined load, not 15 lazy loads


class TestKnowledgeGraph:
    def test_nodes_created_and_synced(self, client, db, student_user):
        _, topics = build_academic(db, student_user, topics=("A", "B"), mastery=55)
        h = auth_headers(student_user)
        body = client.get("/api/intelligence/knowledge-graph", headers=h).get_json()
        assert {n["name"] for n in body["nodes"]} == {"A", "B"}
        assert all(n["mastery"] == 55 for n in body["nodes"])
        assert KnowledgeNode.query.filter_by(user_id=student_user.id).count() == 2
        # idempotent
        client.get("/api/intelligence/knowledge-graph", headers=h)
        assert KnowledgeNode.query.filter_by(user_id=student_user.id).count() == 2

    def test_edges(self, client, db, student_user, other_student):
        build_academic(db, student_user, topics=("A", "B"))
        h = auth_headers(student_user)
        a, b = client.get("/api/intelligence/knowledge-graph", headers=h).get_json()["nodes"]
        resp = client.post("/api/intelligence/knowledge-graph/edges", headers=h,
                           json={"source_id": a["id"], "target_id": b["id"]})
        assert resp.status_code == 201
        graph = client.get("/api/intelligence/knowledge-graph", headers=h).get_json()
        assert len(graph["edges"]) == 1
        assert a["id"] in [n for n in graph["nodes"] if n["id"] == b["id"]][0]["prerequisite_ids"]
        assert client.post("/api/intelligence/knowledge-graph/edges", headers=h,
                           json={"source_id": a["id"], "target_id": a["id"]}).status_code == 400
        # someone else cannot link my nodes
        resp = client.post("/api/intelligence/knowledge-graph/edges", headers=auth_headers(other_student),
                           json={"source_id": a["id"], "target_id": b["id"]})
        assert resp.status_code == 400


class TestFocus:
    def test_focus_roundtrip_and_validation(self, client, student_user):
        h = auth_headers(student_user)
        assert client.post("/api/intelligence/focus", headers=h,
                           json={"planned_minutes": 25, "focused_seconds": 1200}).status_code == 201
        listed = client.get("/api/intelligence/focus", headers=h).get_json()["sessions"]
        assert listed[0]["focused_minutes"] == 20.0
        assert client.post("/api/intelligence/focus", headers=h, json={"planned_minutes": "lots"}).status_code == 400
        overview = client.get("/api/intelligence/overview", headers=h).get_json()
        assert overview["productivity"]["focus_minutes"] == 20.0


class TestCalendarExport:
    def test_ics_has_real_timestamps_and_escapes_text(self, client, db, student_user):
        _, (topic,) = build_academic(db, student_user, topics=("Vectors, Matrices; and more",))
        day = local_today() + timedelta(days=2)
        db.session.add(ScheduleEntry(user_id=student_user.id, topic_id=topic.id, scheduled_date=day,
                                     scheduled_start_time=time(9, 30), duration_minutes=60))
        db.session.commit()
        resp = client.get("/api/intelligence/calendar.ics", headers=auth_headers(student_user))
        assert resp.status_code == 200 and resp.mimetype == "text/calendar"
        text = resp.get_data(as_text=True)
        assert "{start}" not in text  # regression: literal placeholder used to be emitted
        assert f"DTSTART:{day.strftime('%Y%m%d')}T093000" in text
        assert f"DTEND:{day.strftime('%Y%m%d')}T103000" in text
        assert "DTSTAMP:" in text
        assert "Vectors\\, Matrices\\; and more" in text
        assert text.endswith("END:VCALENDAR\r\n")

    def test_ics_only_contains_own_entries(self, client, db, student_user, other_student):
        _, (topic,) = build_academic(db, other_student)
        db.session.add(ScheduleEntry(user_id=other_student.id, topic_id=topic.id,
                                     scheduled_date=local_today(), duration_minutes=30))
        db.session.commit()
        text = client.get("/api/intelligence/calendar.ics", headers=auth_headers(student_user)).get_data(as_text=True)
        assert "BEGIN:VEVENT" not in text


class TestPortfolio:
    def test_rejects_script_urls(self, client, student_user):
        h = auth_headers(student_user)
        for bad in ("javascript:alert(1)", "data:text/html,<script>", "ftp://x"):
            assert client.post("/api/intelligence/portfolio", headers=h,
                               json={"title": "x", "evidence_url": bad}).status_code == 400
        ok = client.post("/api/intelligence/portfolio", headers=h,
                         json={"title": "x", "evidence_url": "https://example.com/p", "skills": ["python"]})
        assert ok.status_code == 201
        assert client.post("/api/intelligence/portfolio", headers=h,
                           json={"title": "x", "skills": "not-a-list"}).status_code == 400
        items = client.get("/api/intelligence/portfolio", headers=h).get_json()["items"]
        assert items[0]["evidence_url"] == "https://example.com/p"


class TestExamSimulation:
    def test_needs_enough_questions_then_completes(self, client, db, student_user):
        unit, (topic,) = build_academic(db, student_user)
        h = auth_headers(student_user)
        add_questions(db, topic, 2)
        assert client.post("/api/intelligence/exam-simulations", headers=h,
                           json={"unit_id": unit.id}).status_code == 400
        add_questions(db, topic, 6)
        resp = client.post("/api/intelligence/exam-simulations", headers=h,
                           json={"unit_id": unit.id, "question_count": 5})
        assert resp.status_code == 201 and len(resp.get_json()["question_ids"]) == 5
        sim_id = resp.get_json()["simulation_id"]
        assert client.get(f"/api/intelligence/exam-simulations/{sim_id}", headers=h).get_json()["status"] == "in_progress"
        assert client.post(f"/api/intelligence/exam-simulations/{sim_id}/complete", headers=h,
                           json={"quiz_session_ids": ["a"]}).status_code == 400
        assert client.post(f"/api/intelligence/exam-simulations/{sim_id}/complete", headers=h,
                           json={"quiz_session_ids": [12345]}).status_code == 400

    def test_foreign_unit_and_simulation(self, client, db, student_user, other_student):
        unit, (topic,) = build_academic(db, other_student)
        add_questions(db, topic, 6)
        assert client.post("/api/intelligence/exam-simulations", headers=auth_headers(student_user),
                           json={"unit_id": unit.id}).status_code == 404
        sim = client.post("/api/intelligence/exam-simulations", headers=auth_headers(other_student),
                          json={"unit_id": unit.id, "question_count": 5}).get_json()["simulation_id"]
        assert client.get(f"/api/intelligence/exam-simulations/{sim}",
                          headers=auth_headers(student_user)).status_code == 404


class TestGroups:
    def test_create_and_join(self, client, student_user, other_student):
        created = client.post("/api/intelligence/groups", headers=auth_headers(student_user),
                              json={"name": "Study crew"}).get_json()
        assert client.post("/api/intelligence/groups/join", headers=auth_headers(other_student),
                           json={"invite_code": created["invite_code"]}).status_code == 200
        # joining twice is idempotent
        assert client.post("/api/intelligence/groups/join", headers=auth_headers(other_student),
                           json={"invite_code": created["invite_code"]}).status_code == 200
        groups = client.get("/api/intelligence/groups", headers=auth_headers(other_student)).get_json()["groups"]
        assert [g["name"] for g in groups] == ["Study crew"]
        assert client.post("/api/intelligence/groups/join", headers=auth_headers(other_student),
                           json={"invite_code": ""}).status_code == 404


class TestRecovery:
    def test_reflows_overdue_work_within_daily_cap(self, client, db, student_user):
        _, (topic,) = build_academic(db, student_user)
        for i in range(4):
            db.session.add(ScheduleEntry(user_id=student_user.id, topic_id=topic.id,
                                         scheduled_date=local_today() - timedelta(days=i + 1),
                                         duration_minutes=45, status="Pending"))
        db.session.commit()
        body = client.post("/api/intelligence/recovery", headers=auth_headers(student_user)).get_json()
        assert body["moved"] == 4
        per_day = {}
        for item in body["plan"]:
            per_day[item["date"]] = per_day.get(item["date"], 0) + item["duration_minutes"]
        assert max(per_day.values()) <= body["daily_cap_minutes"]
        assert all(date.fromisoformat(d) >= local_today() for d in per_day)


class TestAssignmentsAndTutor:
    def test_assignment_heuristic_and_coverage(self, client, monkeypatch, student_user):
        monkeypatch.setattr("app.routes.intelligence.ai_assignment_analysis", lambda *a: None)
        h = auth_headers(student_user)
        text = "1. Explain the water cycle in detail (10 marks)\n2. Draw a labelled diagram of the process\n- ok"
        body = client.post("/api/intelligence/assignments/analyze", headers=h,
                           json={"title": "Geo", "text": text}).get_json()
        assert len(body["requirements"]) == 2 and body["requirements"][0]["marks"] == 10
        reqs = body["requirements"]
        reqs[0]["complete"] = True
        updated = client.patch(f"/api/intelligence/assignments/{body['id']}", headers=h,
                               json={"requirements": reqs}).get_json()
        assert updated["coverage"] == 50.0
        assert client.post("/api/intelligence/assignments/analyze", headers=h, json={"text": " "}).status_code == 400

    def test_tutor_falls_back_when_ai_unavailable_and_retrieves_own_sources(self, client, db, monkeypatch, student_user):
        def boom(*a):
            raise RuntimeError("no ai")
        monkeypatch.setattr("app.routes.intelligence.ai_tutor", boom)
        _, (topic,) = build_academic(db, student_user)
        doc = DocumentUpload(topic_id=topic.id, file_name="n.pdf", stored_path="/tmp/n.pdf")
        db.session.add(doc)
        db.session.flush()
        db.session.add(SourceFragment(document_id=doc.id, ordinal=0, start_offset=0, end_offset=10,
                                      paragraph_index=0, text_hash="h", text="Photosynthesis converts light energy"))
        db.session.commit()
        resp = client.post("/api/intelligence/tutor", headers=auth_headers(student_user),
                           json={"question": "explain photosynthesis", "mode": "tutor", "topic_id": topic.id})
        body = resp.get_json()
        assert resp.status_code == 200 and body["ai_enabled"] is False
        assert body["retrieved_sources"] and "Photosynthesis" in body["retrieved_sources"][0]["text"]

    def test_tutor_never_retrieves_other_students_documents(self, client, db, monkeypatch, student_user, other_student):
        monkeypatch.setattr("app.routes.intelligence.ai_tutor", lambda *a: None)
        _, (theirs,) = build_academic(db, other_student)
        doc = DocumentUpload(topic_id=theirs.id, file_name="n.pdf", stored_path="/tmp/n.pdf")
        db.session.add(doc)
        db.session.flush()
        db.session.add(SourceFragment(document_id=doc.id, ordinal=0, start_offset=0, end_offset=10,
                                      paragraph_index=0, text_hash="h", text="secret photosynthesis notes"))
        db.session.commit()
        build_academic(db, student_user, unit_name="Mine")
        body = client.post("/api/intelligence/tutor", headers=auth_headers(student_user),
                           json={"question": "photosynthesis"}).get_json()
        assert body["retrieved_sources"] == []


class TestAdminEndpoints:
    def test_review_queue_is_admin_only_and_updates(self, client, db, student_user, admin_user):
        item = AIReviewItem(review_type="low_grounding", target_type="question", target_id=1, reason="x")
        db.session.add(item)
        db.session.commit()
        assert client.get("/api/intelligence/admin/review-queue", headers=auth_headers(student_user)).status_code == 403
        listed = client.get("/api/intelligence/admin/review-queue", headers=auth_headers(admin_user)).get_json()
        assert listed["items"][0]["status"] == "open"
        bad = client.patch(f"/api/intelligence/admin/review-queue/{item.id}", headers=auth_headers(admin_user),
                           json={"status": "nope"})
        assert bad.status_code == 400
        ok = client.patch(f"/api/intelligence/admin/review-queue/{item.id}", headers=auth_headers(admin_user),
                          json={"status": "approved", "reviewer_note": "fine"})
        assert ok.status_code == 200
        db.session.refresh(item)
        assert item.status == "approved" and item.reviewer_id == admin_user.id and item.reviewed_at

    def test_institution_dashboard_access_and_counts(self, client, db, student_user, admin_user):
        build_academic(db, student_user, mastery=20, exam_in_days=3)
        assert client.get("/api/intelligence/institution/dashboard",
                          headers=auth_headers(student_user)).status_code == 403
        body = client.get("/api/intelligence/institution/dashboard", headers=auth_headers(admin_user)).get_json()
        assert body["students"] == 1 and body["at_risk_students"] == 1 and body["average_mastery"] == 20.0

    def test_institution_dashboard_query_count_does_not_grow_with_students(self, client, db, admin_user):
        def measure():
            statements = []

            def count(conn, cursor, statement, *a):
                statements.append(statement)

            event.listen(db.engine, "before_cursor_execute", count)
            try:
                resp = client.get("/api/intelligence/institution/dashboard", headers=auth_headers(admin_user))
            finally:
                event.remove(db.engine, "before_cursor_execute", count)
            assert resp.status_code == 200
            return len(statements)

        measure()  # warm-up: the first request pays one-time costs (session, activity tracking)
        for i in range(3):
            u = make_user(db, email=f"s{i}@example.com")
            build_academic(db, u, topics=("a", "b"), unit_name=f"U{i}a")
            build_academic(db, u, topics=("c",), unit_name=f"U{i}b")
        small = measure()
        for i in range(3, 30):
            u = make_user(db, email=f"s{i}@example.com")
            build_academic(db, u, topics=("a", "b"), unit_name=f"U{i}a")
            build_academic(db, u, topics=("c",), unit_name=f"U{i}b")
        large = measure()
        # Adding 27 more students (54 more units) must not add ~1 query per
        # student/unit the way the original O(students x units) loop did -
        # a handful of queries of slack covers incidental, count-independent
        # one-time costs (e.g. a rate-limiter backend's first-use setup)
        # without masking real O(n) regressions.
        assert large - small <= 3, f"query count grew with student count: {small} -> {large}"


class TestSecurityAndExport:
    def test_security_centre(self, client, student_user):
        body = client.get("/api/intelligence/security", headers=auth_headers(student_user)).get_json()
        assert body["email_verified"] is True and body["events"] == []

    def test_export_contains_only_expected_fields(self, client, db, student_user):
        db.session.add(AcademicGoal(user_id=student_user.id, title="g"))
        db.session.commit()
        resp = client.get("/api/intelligence/export", headers=auth_headers(student_user))
        assert resp.status_code == 200
        data = resp.get_json()
        assert {"profile", "goals", "portfolio", "reviews", "semesters", "units", "topics", "quiz_sessions", "schedule",
                "payments", "subscriptions", "evidence_events", "study_groups", "notes"} <= set(data)
        assert "password_hash" not in resp.get_data(as_text=True)
        assert set(data["goals"][0]) == {"id", "title", "target_type", "target_value", "unit_id", "due_date", "status"}
