import importlib.util
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("ai_service",ROOT/"app/services/ai_service.py")
mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)

def test_session_environment_accepts_grounded_structured_output(monkeypatch):
    monkeypatch.setattr(mod,"_call",lambda *a,**k: '{"objective":"Explain 1NF","action":"Read the allocated definition and classify two examples","success_check":"Explain 1NF without notes","summary":["1NF requires atomic values"],"explanations":["Repeating groups violate atomicity"],"examples":["Classify a table with repeated phone numbers"],"common_mistakes":["Confusing 1NF with 2NF"],"self_check":["What makes a value atomic?"],"activity_type":"retrieval_practice","confidence":0.91}')
    out=mod.session_environment("Normalization","1NF","1NF requires atomic values.",60,"Medium",65)
    assert out["confidence"]==0.91
    assert out["activity_type"]=="retrieval_practice"
    assert out["objective"]=="Explain 1NF"

def test_session_environment_rejects_missing_required_fields(monkeypatch):
    monkeypatch.setattr(mod,"_call",lambda *a,**k: '{"objective":"Explain 1NF"}')
    assert mod.session_environment("Normalization","1NF","1NF requires atomic values.",60,"Medium") is None

def test_session_environment_rejects_invalid_confidence(monkeypatch):
    monkeypatch.setattr(mod,"_call",lambda *a,**k: '{"objective":"x","action":"y","success_check":"z","summary":[],"explanations":[],"examples":[],"common_mistakes":[],"self_check":[],"activity_type":"read_explain","confidence":"bad"}')
    assert mod.session_environment("T","S","source",50,"Medium") is None
