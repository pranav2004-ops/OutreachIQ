"""
Live smoke-test script for OutreachIQ.
Requires GROQ_API_KEY and TAVILY_API_KEY in .env.

Usage:
    python tests/test_example.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.agents.orchestrator import AlreadyProcessedError, generate_cold_email
from app.config import validate_settings
from app.db import init_db


def main():
    problems = validate_settings()
    if problems:
        print("Missing configuration:")
        for problem in problems:
            print(f"  - {problem}")
        print("\nCopy .env.example to .env and fill in your API keys first.")
        return

    init_db()

    try:
        result = generate_cold_email("Webflow", "https://webflow.com")
    except AlreadyProcessedError as exc:
        print("Already processed. Existing record:")
        print(json.dumps(exc.existing, indent=2))
        return

    print(json.dumps(result.model_dump(), indent=2))


if __name__ == "__main__":
    main()
