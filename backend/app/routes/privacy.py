"""Student data control: AI-use notice and opt-out, per-document deletion, account erasure, privacy policy.

Everything here is described honestly from what the code does.  The policy text is a template that
the operator must review (and complete with a contact address) before institutional use.
"""
from flask import Blueprint, current_app, g, jsonify, request

from app.extensions import db, limiter
from app.feature_models import Concept, ContentArtifact, QuestionProvenance
from app.models import DocumentUpload, Question, Semester, Topic, Unit
from app.services import ai_service
from app.services.audit import log_action
from app.services.security import clear_auth_cookies
from app.utils.auth_utils import login_required, verify_password

privacy_bp = Blueprint("privacy", __name__, url_prefix="/api/privacy")

POLICY_VERSION = "2026-11-11"

AI_FEATURES = [
    {"feature": "AI question writing", "sends": "Text from the notes you upload (excerpts), your topic and unit names.",
     "if_opted_out": "Questions are written by StudyPulse's own rule-based writer instead."},
    {"feature": "AI tutor / grounded copilot", "sends": "The question you type and the passages of your notes that match it.",
     "if_opted_out": "The tutor is unavailable and says so. It does not invent an answer."},
    {"feature": "Second opinion on written answers", "sends": "The question, the reference answer and your answer, only when the word matcher is unsure.",
     "if_opted_out": "The word-based mark is kept and flagged for you to check."},
    {"feature": "Meaning-based search (embeddings)", "sends": "Passages of your notes, so they can be searched by meaning.",
     "if_opted_out": "Search uses word matching only."},
    {"feature": "Session summaries and objectives", "sends": "The text of the section you are about to study.",
     "if_opted_out": "A plain template is used."},
]

NEVER_SENT_TO_AI = ["Your name, email address, password or phone number", "Payment details",
                    "Your mastery, readiness, risk and timetable numbers (these are computed inside StudyPulse)"]

def build_policy():
    return {
        "version": POLICY_VERSION,
        "title": "StudyPulse Privacy Policy",
        "sections": [
            {"heading": "What StudyPulse stores", "body": [
                "Your account details (name, email, a hashed password).",
                "The documents you upload and the text extracted from them, and the questions made from them.",
                "Your quiz answers, scores, study sessions, timetable and the learning measures computed from them (mastery, readiness, risk).",
                "Payment records, if you subscribe. These are kept for accounting even after you delete your account, with your personal details removed."]},
            {"heading": "What may be sent to an external AI service", "body": [
                "StudyPulse's core learning calculations run inside StudyPulse. External AI services are optional helpers.",
                "When AI is switched on for you, the items listed under 'AI use' may be sent to the AI provider chosen by the StudyPulse operator.",
                "The provider's own terms apply to anything it receives. Some free AI plans allow the provider to use submitted content to improve its products, so do not upload material you are not allowed to share.",
                "Content already sent to a provider cannot be recalled by StudyPulse. Opting out stops any further sending."]},
            {"heading": "Your choices", "body": [
                "Opt out of all AI processing at any time in Privacy settings. StudyPulse keeps working; AI-only features decline honestly.",
                "Delete a single document, a topic, a unit or a semester. Stored files and derived text, concepts and questions go with it.",
                "Export your data at any time.",
                "Delete your account. Your study data and files are erased; payment records are anonymised, not kept in your name.",
                "Backups may keep a copy of deleted data until they expire."]},
            {"heading": "Security", "body": [
                "Passwords are hashed. Sessions use secure cookies and can be ended on every device.",
                "Your notes are visible only to your account. Administrators can remove content that breaks the acceptable-use rules."]},
            {"heading": "Contact", "body": [
                "Questions or requests about your data: use 'Report an issue' in the app" +
                (f", or email {current_app.config.get('PRIVACY_CONTACT_EMAIL')}" if current_app.config.get("PRIVACY_CONTACT_EMAIL") else "") + "."]},
        ],
    }


@privacy_bp.get("/policy")
def policy():
    """Public: the privacy policy text (no login needed, so it can be read before signing up)."""
    data = build_policy()
    data["ai_use"] = {"features": AI_FEATURES, "never_sent": NEVER_SENT_TO_AI}
    return jsonify(data)


@privacy_bp.get("")
@login_required
def my_privacy():
    user = g.current_user
    return jsonify({
        "ai_processing_opt_out": bool(user.ai_processing_opt_out),
        "ai_available": bool(ai_service.providers()),
        "ai_active_for_you": ai_service.enabled_for(user),
        "ai_use": {"features": AI_FEATURES, "never_sent": NEVER_SENT_TO_AI},
        "policy_version": POLICY_VERSION,
        "your_rights": {"export": "/api/intelligence/export", "delete_document": "/api/privacy/documents/<id>",
                        "delete_account": "/api/privacy/account"},
    })


@privacy_bp.put("/ai")
@login_required
def set_ai_opt_out():
    data = request.get_json(silent=True) or {}
    if not isinstance(data.get("opt_out"), bool):
        return jsonify({"error": "opt_out must be true or false."}), 400
    g.current_user.ai_processing_opt_out = data["opt_out"]
    db.session.commit()
    log_action(g.current_user, "ai_opt_out" if data["opt_out"] else "ai_opt_in", "user", g.current_user.id)
    return jsonify({"ai_processing_opt_out": data["opt_out"],
                    "message": "AI processing is OFF for your content." if data["opt_out"] else "AI processing is ON for your content."})


@privacy_bp.delete("/documents/<int:document_id>")
@login_required
def delete_document(document_id):
    """Delete ONE document: the file, extracted text, passages, concepts, and the questions made only from it."""
    doc = (DocumentUpload.query.join(Topic, Topic.id == DocumentUpload.topic_id).join(Unit, Unit.id == Topic.unit_id)
           .join(Semester, Semester.id == Unit.semester_id)
           .filter(DocumentUpload.id == document_id, Semester.user_id == g.current_user.id).first())
    if not doc:
        return jsonify({"error": "Document not found."}), 404
    topic_id = doc.topic_id
    removed_questions = 0
    artifact_ids = [a.id for a in ContentArtifact.query.filter_by(document_upload_id=doc.id).all()]
    if artifact_ids:
        q_ids = {r.question_id for r in QuestionProvenance.query.filter(QuestionProvenance.artifact_id.in_(artifact_ids)).all()}
        for qid in q_ids:
            others = (QuestionProvenance.query.filter(QuestionProvenance.question_id == qid,
                                                      ~QuestionProvenance.artifact_id.in_(artifact_ids)).count())
            if others == 0:                       # made only from this document
                q = db.session.get(Question, qid)
                if q is not None:
                    db.session.delete(q)
                    removed_questions += 1
    removed_concepts = Concept.query.filter(Concept.topic_id == topic_id,
                                            Concept.concept_key.like(f"section:{doc.id}:%")).delete(synchronize_session=False)
    db.session.delete(doc)                        # file + artifacts are removed on commit (and kept on rollback)
    db.session.commit()
    log_action(g.current_user, "delete_document", "pdf_upload", document_id)
    return jsonify({"message": "Document deleted.", "questions_removed": removed_questions, "concepts_removed": removed_concepts,
                    "note": "Questions that cannot be traced to a single document are kept; delete the topic to remove them."}), 200


@privacy_bp.delete("/account")
@login_required
@limiter.limit("5 per hour")
def erase_account():
    """Permanently erase the signed-in student's account and everything personal."""
    from app.routes.superadmin import _erase_user
    user = g.current_user
    if user.is_protected or user.role != "student":
        return jsonify({"error": "This account type cannot be erased here. Contact the system owner."}), 403
    data = request.get_json(silent=True) or {}
    if data.get("confirm") != "DELETE MY ACCOUNT":
        return jsonify({"error": "Type DELETE MY ACCOUNT to confirm."}), 400
    if not verify_password(str(data.get("password") or ""), user.password_hash):
        return jsonify({"error": "Password is incorrect."}), 403
    email, uid = user.email, user.id
    mode = _erase_user(user)
    db.session.commit()
    current_app.logger.info("[privacy] account %s erased (%s)", uid, mode)
    response = jsonify({"message": "Your account has been erased." if mode != "anonymised" else
                        "Your account has been erased. Payment records were kept for accounting with your personal details removed."})
    clear_auth_cookies(response)
    return response, 200
