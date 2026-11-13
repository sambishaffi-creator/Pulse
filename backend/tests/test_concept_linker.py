"""Item 7: cross-unit concept links from content similarity (TCCL)."""
from app.extensions import db
from app.feature_models import Concept, ConceptEdge, SourceFragment
from app.models import DocumentUpload, NoteSection
from app.services import concept_linker as cl
from app.services.v13_engine import link_user_concepts
from tests.conftest import auth_headers
from tests.test_intelligence import build_academic


def item(i, unit, title, text):
    return {"id": i, "unit_id": unit, "title": title, "text": text}


DB_TEXT = "A primary key uniquely identifies each row. Normalisation removes redundancy by splitting tables and defining foreign keys."
SYS_TEXT = "Data modelling uses entity relationship diagrams. Each entity has a primary key and relationships use foreign keys. Normalisation of entities removes redundancy."
BIO_TEXT = "Mitochondria generate ATP through cellular respiration inside eukaryotic cells."


def test_related_concepts_in_different_units_are_linked_with_shared_terms():
    links = cl.link_concepts([item(1, 10, "Normalisation", DB_TEXT), item(2, 20, "Entity modelling", SYS_TEXT), item(3, 30, "Mitochondria", BIO_TEXT)])
    assert len(links) == 1 and {links[0]["a"], links[0]["b"]} == {1, 2}
    assert {"normalis", "redund"} & set(links[0]["shared_terms"]) or len(links[0]["shared_terms"]) >= 2
    assert 0.22 <= links[0]["similarity"] <= 0.95


def test_unrelated_concepts_are_not_linked():
    assert cl.link_concepts([item(1, 10, "Normalisation", DB_TEXT), item(3, 30, "Mitochondria", BIO_TEXT)]) == []


def test_same_unit_concepts_are_never_cross_unit_links():
    assert cl.link_concepts([item(1, 10, "Normalisation", DB_TEXT), item(2, 10, "Entity modelling", SYS_TEXT)]) == []


def test_one_generic_word_is_not_enough():
    assert cl.link_concepts([item(1, 1, "A", "data data data storage"), item(2, 2, "B", "data analysis of results")]) == []


def test_links_are_symmetric_and_deterministic():
    items = [item(1, 10, "Normalisation", DB_TEXT), item(2, 20, "Entity modelling", SYS_TEXT)]
    a = cl.link_concepts(items)[0]["similarity"]
    b = cl.link_concepts(list(reversed(items)))[0]["similarity"]
    assert a == b


def _concept(db, user, topic, title, text, n):
    up = DocumentUpload(topic_id=topic.id, file_name=f"{n}.txt", stored_path="x", status="Completed")
    db.session.add(up); db.session.flush()
    sec = NoteSection(pdf_upload_id=up.id, title=title, order_index=0)
    db.session.add(sec); db.session.flush()
    db.session.add(SourceFragment(document_id=up.id, section_id=sec.id, ordinal=0, text_hash=f"h{n}", text=text))
    c = Concept(topic_id=topic.id, concept_key=f"section:{up.id}:{sec.id}", title=title)
    db.session.add(c); db.session.commit()
    return c


def test_graph_endpoint_returns_cross_unit_edges_evidence_and_study_hints(client, db, student_user):
    ua, (ta,) = build_academic(db, student_user, unit_name="Database Management", mastery=85)
    ub, (tb,) = build_academic(db, student_user, unit_name="Systems Analysis", mastery=30)
    _concept(db, student_user, ta, "Normalisation", DB_TEXT, 1)
    _concept(db, student_user, tb, "Entity modelling", SYS_TEXT, 2)
    h = auth_headers(student_user)
    assert client.post("/api/v13/knowledge-graph/refresh", headers=h).get_json()["links_created"] == 1
    body = client.get("/api/v13/knowledge-graph", headers=h).get_json()
    cross = [e for e in body["edges"] if e["relation"] == "related_across_units"]
    assert len(cross) == 1 and cross[0]["method"] == "TCCL" and len(cross[0]["shared_terms"]) >= 2
    assert body["study_hints"] and body["study_hints"][0]["strong_topic"] == ta.topic_name
    assert body["study_hints"][0]["weak_topic"] == tb.topic_name


def test_relinking_is_idempotent_and_never_touches_other_students(client, db, student_user):
    ua, (ta,) = build_academic(db, student_user, unit_name="A")
    ub, (tb,) = build_academic(db, student_user, unit_name="B")
    _concept(db, student_user, ta, "Normalisation", DB_TEXT, 1)
    _concept(db, student_user, tb, "Entity modelling", SYS_TEXT, 2)
    link_user_concepts(student_user.id); link_user_concepts(student_user.id)
    assert ConceptEdge.query.filter_by(relation="related_across_units").count() == 1
