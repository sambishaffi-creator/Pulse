"""Check that your AI provider settings work, before you rely on them.

Run it from the backend folder with your settings loaded (your .env file or exported
variables):

    python check_ai.py

It makes three tiny requests and tells you in plain words what worked.
"""
import sys

# Plain `python check_ai.py` does not load .env files by itself (only the `flask` command does),
# so load backend/.env here, if it exists. Variables already set in your shell win.
from dotenv import load_dotenv

load_dotenv()

from app import create_app  # noqa: E402  (must come after load_dotenv)


def main():
    app = create_app()
    with app.app_context():
        from app.services import ai_service as ai, semantic_service as sem
        print("Settings seen by the app:")
        print(f"  style     : {ai._style()}  (AI_API_STYLE)")
        print(f"  base URL  : {ai._cfg('AI_BASE_URL') or ai.DEFAULT_BASE_URL}")
        print(f"  model     : {ai._cfg('AI_MODEL') or '(not set)'}")
        print(f"  embeddings: {ai._cfg('AI_EMBEDDING_MODEL') or '(not set - meaning-based search stays off)'}")
        if not ai.enabled():
            print("\nAI is OFF. It needs AI_API_KEY and AI_MODEL (and AI_ENABLED not set to false).")
            return 1
        failures = 0

        print("\n1. Plain question ...", end=" ")
        try:
            reply = ai._call("Answer in one short sentence.", "What is the capital of Kenya?", max_output_tokens=300, timeout=30)
            print("OK" if reply else "EMPTY REPLY")
            print(f"   reply: {reply!r}")
            failures += 0 if reply else 1
        except Exception as exc:  # noqa: BLE001
            print(f"FAILED ({type(exc).__name__}: {str(exc)[:200]})")
            print("   Common causes: wrong AI_BASE_URL, wrong AI_API_STYLE (try 'chat'), wrong model name, bad key.")
            return 1

        print("2. Judging a written answer ...", end=" ")
        verdict = sem.judge_answer("What do mitochondria do?", "Mitochondria generate ATP through cellular respiration",
                                   "They make energy for the cell")
        print(f"OK -> {verdict}" if verdict else "NO USABLE VERDICT (the model did not return the JSON the app expects)")
        failures += 0 if verdict else 1

        if sem.embeddings_enabled():
            print("3. Embeddings ...", end=" ")
            vectors = sem.embed(["mitochondria make energy", "the French revolution"])
            print(f"OK ({len(vectors[0])} numbers per passage)" if vectors else "FAILED (check AI_EMBEDDING_MODEL and that the provider offers /embeddings)")
            failures += 0 if vectors else 1
        else:
            print("3. Embeddings ... skipped (AI_EMBEDDING_MODEL not set)")

        print("\nAll good." if not failures else f"\n{failures} check(s) need attention.")
        return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
