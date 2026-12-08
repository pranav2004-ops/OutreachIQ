"""
Orchestrator: coordinates research, lead scoring, hook extraction, drafting,
self-review, deduplication, rate limiting, and SQLite persistence.
"""
import json
import time
from typing import Optional

from app.config import settings
from app.db import (
    check_rate_limit,
    get_saved_lead,
    has_been_processed,
    save_lead_and_email,
)
from app.schemas import (
    EmailTone,
    GenerateEmailResponse,
    ResearchData,
    normalize_company_url,
    normalize_tone,
)
from app.scoring import score_lead
from app.agents.research_agent import run_research_agent
from app.agents.hook_extractor import run_hook_extractor, select_best_hook
from app.agents.email_writer import run_email_writer
from app.agents.email_reviewer import run_email_reviewer


class AlreadyProcessedError(Exception):
    """Raised when the same company/domain and tone were already generated."""

    def __init__(self, existing: dict):
        self.existing = existing
        super().__init__(f"Company already processed: {existing.get('company_name')}")


def generate_cold_email(
    company_name: str,
    company_url: str,
    tone: EmailTone = "professional",
    target_industry: Optional[str] = None,
) -> GenerateEmailResponse:
    """Run the end-to-end 5-agent outbound pipeline for a single company."""
    start = time.monotonic()

    cleaned_name = (company_name or "").strip()
    if not cleaned_name:
        raise ValueError("company_name must not be empty.")
    normalized_url = normalize_company_url(company_url)
    resolved_tone = normalize_tone(tone)

    check_rate_limit()

    existing = has_been_processed(cleaned_name, normalized_url, tone=resolved_tone)
    if existing:
        raise AlreadyProcessedError(existing)

    saved_lead = get_saved_lead(cleaned_name, normalized_url)
    research_data: Optional[ResearchData] = None
    if saved_lead and saved_lead.get("research_json"):
        try:
            cached = json.loads(saved_lead["research_json"])
            if isinstance(cached, dict) and cached.get("company_name"):
                research_data = ResearchData(**cached)
        except Exception:
            research_data = None

    if research_data is None:
        research_data = run_research_agent(cleaned_name, normalized_url)

    lead_score = score_lead(research_data, target_industry=target_industry)
    hooks = run_hook_extractor(research_data)
    selected_hook = select_best_hook(hooks, research_data)
    draft = run_email_writer(research_data, selected_hook, tone=resolved_tone)

    attempts = 0
    review = run_email_reviewer(research_data, draft, tone=resolved_tone)
    attempts += 1

    while review.review_result != "PASS" and attempts < settings.MAX_REVIEW_ATTEMPTS:
        draft = review.final_email
        review = run_email_reviewer(research_data, draft, tone=resolved_tone)
        attempts += 1

    review_status = (
        f"PASSED after {attempts} attempt{'s' if attempts != 1 else ''}"
        if review.review_result == "PASS"
        else f"FAILED after {attempts} attempts — best available draft returned"
    )

    elapsed = round(time.monotonic() - start, 2)

    record_id = save_lead_and_email(
        company_name=cleaned_name,
        company_url=normalized_url,
        tone=resolved_tone,
        subject_line=review.final_email.subject_line,
        email_body=review.final_email.email_body,
        selected_hook=selected_hook.hook,
        selected_hook_source_url=selected_hook.source_url,
        hooks=hooks,
        review_status=review_status,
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
        review_status=review_status,
        review_feedback=review.feedback,
        sources_used=research_data.sources_used,
        research_data=research_data,
        lead_score=lead_score,
        lead_id=record_id,
        processing_time_seconds=elapsed,
    )
