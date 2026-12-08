"""
Automated offline test suite for the B2B Sales Agent.
Uses mocked Groq/Tavily responses and an isolated temporary SQLite database.
"""
import io
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import db
from app.agents import hook_extractor, orchestrator
from app.config import settings
from app.llm_client import _strip_json_fences
from app.main import app
from app.schemas import DecisionMaker, ResearchData, normalize_company_url, normalize_tone
from app.scoring import score_lead


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    db_path = str(tmp_path / "test_sent_log.db")
    monkeypatch.setattr(settings, "SENT_LOG_DB_PATH", db_path)
    monkeypatch.setattr(settings, "RATE_LIMIT_PER_MINUTE", 50)
    db._request_timestamps.clear()
    db.init_db()
    yield


def _sample_research(sources=None) -> ResearchData:
    if sources is None:
        sources = [
            "https://webflow.com/blog/series-c-funding",
            "https://techcrunch.com/webflow-ai-launch",
            "https://linkedin.com/company/webflow",
        ]
    return ResearchData(
        company_name="Webflow",
        industry="B2B SaaS / Web Development Platform",
        description="Visual web development platform for marketing and product teams.",
        employee_count="600+",
        funding="$334M Series C",
        recent_news=["Launched AI site builder tools", "Expanded enterprise CMS"],
        tech_stack=["AWS", "React", "Node.js"],
        potential_pain_points=[
            "Scaling outbound enterprise pipeline",
            "Reducing onboarding friction for large teams",
        ],
        key_decision_makers=[
            DecisionMaker(name="Vlad Magdalin", title="CEO"),
            DecisionMaker(name="Linda Tong", title="President"),
        ],
        sources_used=sources,
    )


def _mock_pipeline_dependencies(monkeypatch, research_calls: list | None = None):
    def fake_search(company_name: str, company_url: str):
        if research_calls is not None:
            research_calls.append((company_name, company_url))
        sources = [
            f"{company_url.rstrip('/')}/news/series-b",
            f"https://techcrunch.com/{company_name.lower()}-launch",
            f"https://linkedin.com/company/{company_name.lower()}",
        ]
        text = "\n".join(f"SOURCE: {company_name}\nURL: {u}\nDetails about {company_name}." for u in sources)
        return text, sources

    def fake_llm(system_prompt: str, user_prompt: str, max_retries: int = 2):
        if "senior business intelligence analyst" in system_prompt:
            # Extract company name from user_prompt
            first_line = user_prompt.splitlines()[0]
            name = first_line.replace("Company Name:", "").strip()
            return {
                "company_name": name,
                "industry": "B2B SaaS Software",
                "description": f"{name} builds cloud workflow automation software for teams.",
                "employee_count": "250",
                "funding": "Series B",
                "recent_news": [f"{name} launched new AI workflow engine"],
                "tech_stack": ["Python", "AWS"],
                "potential_pain_points": ["Manual lead qualification", "Enterprise onboarding"],
                "key_decision_makers": [{"name": "Alex Rivera", "title": "VP Sales", "linkedin_url": None}],
            }
        if "personalization hooks" in system_prompt:
            return [
                {
                    "hook": "Congrats on your recent Series B milestone!",
                    "source": "recent_news",
                    "source_url": "https://not-a-real-source.example/fake",
                    "relevance": "Growth stage teams scale outbound quickly.",
                },
                {
                    "hook": "Saw your new AI workflow engine launch.",
                    "source": "launch",
                    "source_url": None,
                    "relevance": "Product launch aligns with GTM acceleration.",
                },
                {
                    "hook": "Noticed you run on AWS and Python.",
                    "source": "tech_stack",
                    "source_url": None,
                    "relevance": "Technical stack fit.",
                },
            ]
        if "senior B2B sales copywriter" in system_prompt:
            tone = "professional"
            for line in user_prompt.splitlines():
                if line.startswith("Requested Tone:"):
                    tone = line.split(":", 1)[1].strip()
                    break
            return {
                "subject_line": f"{tone.title()} idea for your team",
                "email_body": (
                    f"[{tone}] Congrats on your recent Series B milestone. "
                    "You can cut manual lead qualification time in half with your current team. "
                    "Open to a 5-min chat next week?"
                ),
            }
        if "strict sales email critic" in system_prompt:
            draft_section = user_prompt.split("Drafted Email:\n", 1)[1].split("\n\nProvide the review", 1)[0]
            draft_json = json.loads(draft_section)
            return {
                "review_result": "pass",
                "feedback": [],
                "final_email": draft_json,
            }
        raise AssertionError(f"Unexpected prompt: {system_prompt[:60]}")

    monkeypatch.setattr("app.agents.research_agent.search_company", fake_search)
    monkeypatch.setattr("app.agents.research_agent.call_llm_json", fake_llm)
    monkeypatch.setattr("app.agents.hook_extractor.call_llm_json", fake_llm)
    monkeypatch.setattr("app.agents.email_writer.call_llm_json", fake_llm)
    monkeypatch.setattr("app.agents.email_reviewer.call_llm_json", fake_llm)


def test_lead_scoring_requires_supporting_data():
    empty_research = ResearchData(company_name="Mystery Corp")
    empty_score = score_lead(empty_research)
    assert empty_score.score == 0
    assert empty_score.tier == "Low"
    assert "Insufficient verified research data" in empty_score.explanation

    rich_research = _sample_research()
    rich_score = score_lead(rich_research, target_industry="B2B SaaS")
    assert 70 <= rich_score.score <= 100
    assert rich_score.tier == "High"
    assert sum(rich_score.breakdown.values()) == rich_score.score
    assert "source(s)" in rich_score.explanation


def test_validation_and_json_extraction():
    assert normalize_company_url("webflow.com") == "https://webflow.com"
    assert normalize_tone("Friendly") == "friendly"

    with pytest.raises(ValueError):
        normalize_company_url("not a valid url")
    with pytest.raises(ValueError):
        normalize_tone("aggressive")

    raw_with_prose = 'Here is your JSON:\n```json\n{"a": 1, "b": [2, 3]}\n```\nHope this helps!'
    assert json.loads(_strip_json_fences(raw_with_prose)) == {"a": 1, "b": [2, 3]}

    coerced = ResearchData(
        company_name="Acme",
        industry=None,
        recent_news=None,
        tech_stack=None,
    )
    assert coerced.industry == "Information not found"
    assert coerced.recent_news == []


def test_hook_citations_only_use_verified_sources(monkeypatch):
    research = _sample_research()
    monkeypatch.setattr(
        "app.agents.hook_extractor.call_llm_json",
        lambda *_args, **_kwargs: [
            {
                "hook": "Congrats on your Series C funding!",
                "source": "funding news",
                "source_url": "https://hallucinated.example.com/fake",
                "relevance": "Growth stage.",
            }
        ],
    )
    hooks = hook_extractor.run_hook_extractor(research)
    assert len(hooks) == 1
    assert hooks[0].source_url in research.sources_used
    assert hooks[0].source_url == "https://webflow.com/blog/series-c-funding"

    # Empty LLM response safely falls back without IndexError
    monkeypatch.setattr("app.agents.hook_extractor.call_llm_json", lambda *_args, **_kwargs: [])
    fallback_hooks = hook_extractor.run_hook_extractor(research)
    assert len(fallback_hooks) == 1
    selected = hook_extractor.select_best_hook(fallback_hooks, research)
    assert selected.hook == fallback_hooks[0].hook


def test_orchestrator_tones_dedupe_and_history(monkeypatch):
    research_calls = []
    _mock_pipeline_dependencies(monkeypatch, research_calls=research_calls)

    res_pro = orchestrator.generate_cold_email("Webflow", "webflow.com", tone="professional")
    assert res_pro.tone == "professional"
    assert res_pro.lead_score.score > 50
    assert res_pro.selected_hook_source_url in res_pro.sources_used
    assert len(research_calls) == 1
    assert res_pro.review_status == "PASSED after 1 attempt"

    # Duplicate same company/domain + same tone raises AlreadyProcessedError
    with pytest.raises(orchestrator.AlreadyProcessedError):
        orchestrator.generate_cold_email("Webflow Inc", "https://www.webflow.com", tone="professional")

    # Different tone reuses saved research (no extra Tavily search) and doesn't duplicate company in leads
    res_friendly = orchestrator.generate_cold_email("Webflow", "https://webflow.com", tone="friendly")
    assert res_friendly.tone == "friendly"
    assert "[friendly]" in res_friendly.email_body
    assert len(research_calls) == 1

    stats = db.get_dashboard_stats()
    assert stats["total_companies_researched"] == 1
    assert stats["total_emails_generated"] == 2
    assert stats["average_lead_score"] == float(res_pro.lead_score.score)


def test_api_endpoints_batch_history_delete_and_csv_export(monkeypatch):
    _mock_pipeline_dependencies(monkeypatch)
    client = TestClient(app)

    # Single generation
    r1 = client.post(
        "/generate-email",
        json={"company_name": "Linear", "company_url": "linear.app", "tone": "persuasive"},
    )
    assert r1.status_code == 200
    body = r1.json()
    assert body["tone"] == "persuasive"
    assert body["lead_score"]["score"] > 0
    lead_id = body["lead_id"]

    # Duplicate returns 409
    r_dup = client.post(
        "/generate-email",
        json={"company_name": "Linear", "company_url": "https://linear.app", "tone": "persuasive"},
    )
    assert r_dup.status_code == 409

    # Stats & history
    stats_res = client.get("/stats")
    assert stats_res.status_code == 200
    assert stats_res.json()["total_companies_researched"] == 1

    leads_res = client.get("/leads")
    assert leads_res.status_code == 200
    assert len(leads_res.json()) == 1

    detail_res = client.get(f"/leads/{lead_id}")
    assert detail_res.status_code == 200
    assert detail_res.json()["email_body"] == body["email_body"]

    # CSV export
    export_res = client.get("/leads/export")
    assert export_res.status_code == 200
    assert "text/csv" in export_res.headers["content-type"]
    assert "Linear" in export_res.text

    # Batch CSV upload (1 duplicate, 1 new, 1 invalid)
    csv_content = (
        "company_name,company_url\n"
        "Linear,https://linear.app\n"
        "Notion,https://notion.so\n"
        "BrokenCo,\n"
    )
    batch_res = client.post(
        "/generate-emails-batch?tone=persuasive",
        files={"file": ("leads.csv", io.BytesIO(csv_content.encode("utf-8")), "text/csv")},
    )
    assert batch_res.status_code == 200
    batch_data = batch_res.json()
    assert batch_data["total_companies"] == 3
    assert batch_data["succeeded"] == 1
    assert batch_data["skipped_duplicates"] == 1
    assert batch_data["failed"] == 1

    # Delete specific record & verify cleanup
    del_res = client.delete(f"/leads/{lead_id}")
    assert del_res.status_code == 200
    assert client.get(f"/leads/{lead_id}").status_code == 404
    # Re-running Linear with persuasive tone works again after deletion
    r_rerun = client.post(
        "/generate-email",
        json={"company_name": "Linear", "company_url": "https://linear.app", "tone": "persuasive"},
    )
    assert r_rerun.status_code == 200


def test_api_validation_rate_limit_and_sent_log(monkeypatch):
    _mock_pipeline_dependencies(monkeypatch)
    client = TestClient(app)

    # Health check reflects settings
    monkeypatch.setattr(settings, "GROQ_API_KEY", "")
    monkeypatch.setattr(settings, "TAVILY_API_KEY", "")
    health_bad = client.get("/health")
    assert health_bad.status_code == 200
    assert health_bad.json()["status"] == "misconfigured"
    assert len(health_bad.json()["issues"]) == 2

    monkeypatch.setattr(settings, "GROQ_API_KEY", "test-groq")
    monkeypatch.setattr(settings, "TAVILY_API_KEY", "test-tavily")
    health_ok = client.get("/health")
    assert health_ok.status_code == 200
    assert health_ok.json()["status"] == "ok"

    # Request validation
    assert client.post("/generate-email", json={"company_name": "Acme", "company_url": "bad url"}).status_code == 422
    assert client.post("/generate-email", json={"company_name": "Acme", "company_url": "acme.com", "tone": "casual"}).status_code == 422

    # CSV error cases
    bad_cols = client.post(
        "/generate-emails-batch",
        files={"file": ("bad.csv", io.BytesIO(b"name,url\nAcme,acme.com\n"), "text/csv")},
    )
    assert bad_cols.status_code == 400

    bad_utf8 = client.post(
        "/generate-emails-batch",
        files={"file": ("bad.csv", io.BytesIO(b"\xff\xfe\x00\x00"), "text/csv")},
    )
    assert bad_utf8.status_code == 400

    # Multi-tone delete lifecycle + sent-log compatibility
    r1 = client.post("/generate-email", json={"company_name": "Stripe", "company_url": "stripe.com", "tone": "professional"})
    r2 = client.post("/generate-email", json={"company_name": "Stripe", "company_url": "stripe.com", "tone": "friendly"})
    assert r1.status_code == 200 and r2.status_code == 200
    id1 = r1.json()["lead_id"]
    id2 = r2.json()["lead_id"]

    # Deleting 1 tone keeps the company in leads/sent-log
    assert client.delete(f"/leads/{id1}").status_code == 200
    assert len(client.get("/sent-log").json()["companies"]) == 1

    # Deleting the last remaining tone removes the company from leads & sent-log
    assert client.delete(f"/leads/{id2}").status_code == 200
    assert len(client.get("/sent-log").json()["companies"]) == 0
    assert client.delete("/sent-log/Stripe").status_code == 404

    # Rate limit triggers 429 on single endpoint and rate_limited status in batch
    db._request_timestamps.clear()
    monkeypatch.setattr(settings, "RATE_LIMIT_PER_MINUTE", 1)
    assert client.post("/generate-email", json={"company_name": "Figma", "company_url": "figma.com"}).status_code == 200
    assert client.post("/generate-email", json={"company_name": "Vercel", "company_url": "vercel.com"}).status_code == 429

    batch_rl = client.post(
        "/generate-emails-batch",
        files={"file": ("leads.csv", io.BytesIO(b"company_name,company_url\nRaycast,https://raycast.com\n"), "text/csv")},
    )
    assert batch_rl.status_code == 200
    assert batch_rl.json()["rate_limited"] == 1
    assert batch_rl.json()["results"][0]["status"] == "rate_limited"
