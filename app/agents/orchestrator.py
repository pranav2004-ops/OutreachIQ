"""
Prompt 5: Master Orchestrator — chains all 4 agents and adds the guardrails
the original spec was missing: real search, dedupe, rate limiting, scoring,
tone control, source citations, and lead history.
"""
import json
import time
from typing import Optional

from app.config import settings
from app.schemas import (
    EmailTone,
    GenerateEmailResponse,
    ResearchData,
    normalize_company_url,
    normalize_tone,
)
from app.db import (
    check_rate_limit,
    get_saved_lead,
    has_been_processed,
    save_lead_and_email,
)
from app.scoring import score_lead
from app.agents.research_agent import run_research_agent
from app.agents.hook_extractor import run_hook_extractor, select_best_hook
from app.agents.email_writer import run_email_writer
from app.agents.email_reviewer import run_email_reviewer


class AlreadyProcessedError(Exception):
    def __init__(self, existing: dict):
        self.existing = existing
        super().__init__(f"Company already processed: {existing.get('company_name')}")


def generate_cold_email(
    company_name: str,
    company_url: str,
    tone: EmailTone = "professional",
    target_industry: Optional[str] = None,
) -> GenerateEmailResponse:
    start = time.monotonic()

    cleaned_name = (company_name or "").strip()
    if not cleaned_name:
        raise ValueError("company_name must not be empty.")
    normalized_url = normalize_company_url(company_url)
    resolved_tone = normalize_tone(tone)

    # Guardrail 1: rate limit (raises RateLimitExceeded if over the cap)
    check_rate_limit()

    # Guardrail 2: dedupe — prevent duplicate runs for the same company/domain + tone
    existing = has_been_processed(cleaned_name, normalized_url, tone=resolved_tone)
    if existing:
        raise AlreadyProcessedError(existing)

    # Step 1: research (reuse saved research if generating a new tone for an existing company)
    saved_lead = get_saved_lead(cleaned_name, normalized_url)
    research_data: Optional[ResearchData] = None
    if saved_lead and saved_lead.get("research_json"):
        try:
            parsed = json.loads(saved_lead["research_json"])
            if isinstance(parsed, dict) and parsed.get("company_name"):
                research_data = ResearchData(**parsed)
        except Exception:
            research_data = None

    if research_data is None:
        research_data = run_research_agent(cleaned_name, normalized_url)

    # Step 1b: deterministic, evidence-backed lead scoring (0-100)
    lead_score = score_lead(research_data, target_industry=target_industry)

    # Step 2: extract hooks linked to research source URLs
    hooks = run_hook_extractor(research_data)

    # Step 3: pick best hook by priority order
    selected_hook = select_best_hook(hooks, research_data)

    # Step 4: draft email in requested tone
    draft = run_email_writer(research_data, selected_hook, tone=resolved_tone)

    # Step 5: review loop, max MAX_REVIEW_ATTEMPTS
    attempts = 0
    review = run_email_reviewer(research_data, draft, tone=resolved_tone)
    attempts += 1

    while review.review_result != "PASS" and attempts < settings.MAX_REVIEW_ATTEMPTS:
        draft = review.final_email
        review = run_email_reviewer(research_data, draft, tone=resolved_tone)
        attempts += 1

    status = (
        f"PASSED after {attempts} attempt{'s' if attempts != 1 else ''}"
        if review.review_result == "PASS"
        else f"FAILED after {attempts} attempts — best available draft returned"
    )

    elapsed = round(time.monotonic() - start, 2)

    # Record lead + generated email in SQLite history regardless of pass/fail
    record_id = save_lead_and_email(
        company_name=cleaned_name,
        company_url=normalized_url,
        tone=resolved_tone,
        subject_line=review.final_email.subject_line,
        email_body=review.final_email.email_body,
        selected_hook=selected_hook.hook,
        selected_hook_source_url=selected_hook.source_url,
        hooks=hooks,
        review_status=status,
        review_feedback=review.feedback,
        research_data=research_data,
        lead_score=lead_score,
        processing_time_seconds=elapsed,
    )

    return GenerateEmailResponse(
        subject_line=review.final_email.subject_line,
        email_body=review.final_email.email_body,
        tone=resolved_tone,
        hooks_considered=[h.hook for h in hooks],
        hooks_detail=hooks,
        selected_hook=selected_hook.hook,
        selected_hook_source_url=selected_hook.source_url,
        review_status=status,
        review_feedback=review.feedback,
        sources_used=research_data.sources_used,
        research_data=research_data,
        lead_score=lead_score,
        lead_id=record_id,
        processing_time_seconds=elapsed,
    )
