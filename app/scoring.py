"""
Evidence-backed lead scoring (0-100).

Scores a researched lead deterministically using only verified ResearchData
and supporting source URLs, never inventing arbitrary scores without evidence.
"""
from typing import Optional

from app.schemas import LeadScore, ResearchData

_MISSING_SENTINEL = "information not found"

_B2B_RELEVANCE_KEYWORDS = {
    "b2b",
    "saas",
    "software",
    "cloud",
    "ai",
    "artificial intelligence",
    "fintech",
    "developer",
    "devtools",
    "enterprise",
    "platform",
    "api",
    "analytics",
    "cybersecurity",
    "security",
    "ecommerce",
    "martech",
    "crm",
    "automation",
    "productivity",
    "infrastructure",
    "data",
    "workflow",
}


def _is_present(value: Optional[str]) -> bool:
    if not value:
        return False
    cleaned = value.strip().lower()
    return bool(cleaned) and cleaned != _MISSING_SENTINEL


def _clean_items(items: list[str]) -> list[str]:
    return [item.strip() for item in items if _is_present(item)]


def score_lead(research_data: ResearchData, target_industry: Optional[str] = None) -> LeadScore:
    """Compute a grounded 0-100 lead score with a breakdown and short explanation."""
    strengths: list[str] = []
    gaps: list[str] = []

    # 1. Industry relevance (0-25)
    industry_score = 0
    if _is_present(research_data.industry):
        industry_score += 10
        haystack = f"{research_data.industry} {research_data.description}".lower()
        if target_industry and target_industry.strip():
            tokens = [t for t in target_industry.lower().split() if len(t) > 2]
            matches = sum(1 for tok in tokens if tok in haystack)
            if tokens and matches == len(tokens):
                industry_score += 15
            elif matches > 0:
                industry_score += 9
            else:
                industry_score += 2
        else:
            b2b_hits = sum(1 for kw in _B2B_RELEVANCE_KEYWORDS if kw in haystack)
            if b2b_hits >= 3:
                industry_score += 15
            elif b2b_hits >= 1:
                industry_score += 10
            else:
                industry_score += 6
        strengths.append(f"verified industry ({research_data.industry})")
    else:
        gaps.append("industry not found")

    # 2. Company information completeness (0-25)
    info_score = 0
    if _is_present(research_data.description) and len(research_data.description.strip()) >= 20:
        info_score += 7
    else:
        gaps.append("company description missing")

    if _is_present(research_data.employee_count):
        info_score += 6
    else:
        gaps.append("headcount not found")

    if _is_present(research_data.funding):
        info_score += 6
        strengths.append("funding context available")
    else:
        gaps.append("funding not found")

    valid_decision_makers = [
        dm for dm in research_data.key_decision_makers if _is_present(dm.name)
    ]
    if len(valid_decision_makers) >= 2:
        info_score += 6
        strengths.append(f"{len(valid_decision_makers)} decision makers identified")
    elif len(valid_decision_makers) == 1:
        info_score += 4
        strengths.append("1 decision maker identified")
    else:
        gaps.append("decision makers not found")

    # 3. Business fit signals (0-25)
    fit_score = 0
    pain_points = _clean_items(research_data.potential_pain_points)
    tech_stack = _clean_items(research_data.tech_stack)
    recent_news = _clean_items(research_data.recent_news)

    if len(pain_points) >= 2:
        fit_score += 10
        strengths.append("clear pain points")
    elif len(pain_points) == 1:
        fit_score += 5

    if len(tech_stack) >= 2:
        fit_score += 8
    elif len(tech_stack) == 1:
        fit_score += 4

    if len(recent_news) >= 2:
        fit_score += 7
        strengths.append("recent company activity")
    elif len(recent_news) == 1:
        fit_score += 4
        strengths.append("recent news signal")

    if fit_score == 0:
        gaps.append("no pain points, tech stack, or recent news found")

    # 4. Available research & source citations (0-25)
    source_count = len([s for s in research_data.sources_used if _is_present(s)])
    if source_count >= 10:
        research_score = 25
    elif source_count >= 6:
        research_score = 20
    elif source_count >= 3:
        research_score = 15
    elif source_count >= 1:
        research_score = 8
    else:
        research_score = 0
        gaps.append("no supporting source URLs")

    total = min(100, industry_score + info_score + fit_score + research_score)
    if total >= 70:
        tier = "High"
    elif total >= 40:
        tier = "Medium"
    else:
        tier = "Low"

    if total == 0:
        explanation = (
            "Score 0/100 (Low): Insufficient verified research data — no supporting "
            "sources, company profile, or business fit signals were found."
        )
    else:
        strength_text = ", ".join(strengths[:3]) if strengths else "limited verified profile signals"
        gap_text = f" Missing: {', '.join(gaps[:2])}." if gaps else ""
        explanation = (
            f"Score {total}/100 ({tier}): Backed by {source_count} source(s) with "
            f"{strength_text}.{gap_text}"
        )

    return LeadScore(
        score=total,
        tier=tier,
        explanation=explanation,
        breakdown={
            "industry_relevance": industry_score,
            "company_info": info_score,
            "business_fit": fit_score,
            "research_depth": research_score,
        },
    )
