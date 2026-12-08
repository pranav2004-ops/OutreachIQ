"""
Hook Extractor Agent: identifies 3 grounded personalization hooks linked to source URLs.
"""
import re
from typing import Optional

from app.llm_client import call_llm_json
from app.schemas import Hook, ResearchData

SYSTEM_PROMPT = """You are a B2B outbound strategist specializing in evidence-based outreach angles.

Analyze the provided company research and produce THREE concrete personalization hooks
suitable for opening a cold email.

Hook Quality Standards:
- Grounded: every detail must come directly from the provided research JSON.
- Specific: cite real announcements, funding, hires, tech stack, or industry pain points.
- Relevant: tie each observation to a realistic business challenge.
- Citation-backed: set "source_url" to the best matching URL from research_data.sources_used
  (or null if sources_used is empty). Never invent URLs.

Return ONLY a JSON array of 3 objects:
[
  {"hook": "", "source": "", "source_url": null, "relevance": ""}
]
"""

_PRIORITY_BUCKETS: list[tuple[str, ...]] = [
    ("funding", "raised", "series", "seed", "valuation", "round"),
    ("launch", "released", "shipped", "feature", "product", "announced"),
    ("hire", "hired", "joins", "appointed", "vp", "cto", "ceo"),
    ("stack", "aws", "python", "react", "salesforce", "technology", "tech"),
]


def _resolve_hook_source_url(
    hook_text: str,
    source_text: str,
    candidate_url: Optional[str],
    sources_used: list[str],
) -> Optional[str]:
    """Guarantee that source_url is always a verified URL from sources_used."""
    if not sources_used:
        return None

    if candidate_url and candidate_url.strip() in sources_used:
        return candidate_url.strip()

    for url in sources_used:
        if url in (source_text or ""):
            return url

    tokens = set(re.findall(r"[a-z0-9]{4,}", f"{hook_text} {source_text}".lower()))
    best_url = sources_used[0]
    best_score = -1
    for url in sources_used:
        url_tokens = set(re.findall(r"[a-z0-9]{3,}", url.lower()))
        overlap = len(tokens & url_tokens)
        if overlap > best_score:
            best_score = overlap
            best_url = url
    return best_url


def _fallback_hooks(research_data: ResearchData) -> list[Hook]:
    """Build a verified fallback hook when the model returns no usable hook items."""
    primary_url = research_data.sources_used[0] if research_data.sources_used else None
    if research_data.recent_news:
        return [
            Hook(
                hook=f"Noticed your recent update: {research_data.recent_news[0]}",
                source="recent_news",
                source_url=primary_url,
                relevance="Recent momentum creates timely outbound relevance.",
            )
        ]
    if research_data.potential_pain_points:
        return [
            Hook(
                hook=f"Teams in {research_data.industry} often tackle {research_data.potential_pain_points[0]}",
                source="potential_pain_points",
                source_url=primary_url,
                relevance="Addresses an observed industry pain point.",
            )
        ]
    return [
        Hook(
            hook=f"Following {research_data.company_name}'s work in {research_data.industry}.",
            source="company_overview",
            source_url=primary_url,
            relevance="Grounded in verified company profile data.",
        )
    ]


def run_hook_extractor(research_data: ResearchData) -> list[Hook]:
    """Extract up to 3 verified personalization hooks from ResearchData."""
    user_prompt = (
        f"Company Research Data:\n{research_data.model_dump_json(indent=2)}\n\n"
        "Return the JSON array of 3 hooks."
    )
    raw = call_llm_json(SYSTEM_PROMPT, user_prompt)

    if isinstance(raw, dict):
        raw = raw.get("hooks") or next(iter(raw.values()), [])

    hooks: list[Hook] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict) or not item.get("hook"):
                continue
            hook_text = str(item.get("hook", "")).strip()
            source_text = str(item.get("source", "research_data")).strip() or "research_data"
            relevance = (
                str(item.get("relevance", "")).strip()
                or "Relevant to the company's current priorities."
            )
            verified_url = _resolve_hook_source_url(
                hook_text,
                source_text,
                item.get("source_url"),
                research_data.sources_used,
            )
            hooks.append(
                Hook(
                    hook=hook_text,
                    source=source_text,
                    relevance=relevance,
                    source_url=verified_url,
                )
            )

    return hooks or _fallback_hooks(research_data)


def select_best_hook(hooks: list[Hook], research_data: ResearchData) -> Hook:
    """Rank extracted hooks by signal strength: funding > product > hiring > tech stack."""
    if not hooks:
        return _fallback_hooks(research_data)[0]

    for keywords in _PRIORITY_BUCKETS:
        for hook in hooks:
            text = f"{hook.hook} {hook.source}".lower()
            if any(word in text for word in keywords):
                return hook

    return hooks[0]
