"""Dependency-free static security smoke checks for release pipelines."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
TEXT_FILES = [p for p in ROOT.parent.rglob("*") if p.is_file() and p.name != "security_smoke.py" and p.suffix in {".py", ".js", ".jsx", ".html", ".conf", ".yml", ".yaml", ".md", ".env", ".example"}]

def main():
    text = "\n".join(p.read_text(errors="ignore") for p in TEXT_FILES)
    forbidden = [
        "253828649",
        "sambishaffi@gmail.com",
        "dev-secret-change-me-in-production",
        "dev-jwt-secret-change-me",
        "study_planner_pw",
    ]
    for value in forbidden:
        assert value not in text, f"Forbidden credential/default found: {value}"
    auth = (ROOT / "app/utils/auth_utils.py").read_text()
    assert "ACCESS_COOKIE" in auth
    assert "require_csrf" in auth
    frontend_auth = (ROOT.parent / "frontend/src/context/AuthContext.jsx").read_text()
    assert "sp_token" not in frontend_auth
    assert "withCredentials" in (ROOT.parent / "frontend/src/api/client.js").read_text()
    compose = (ROOT.parent / "docker-compose.yml").read_text()
    assert 'ports:\n      - "5432:5432"' not in compose
    assert 'ports:\n      - "6379:6379"' not in compose
    print("StudyPulse security smoke checks: PASS")

if __name__ == "__main__":
    main()
