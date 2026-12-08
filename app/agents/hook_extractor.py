"""
Prompt 2: Hook Extractor Agent
"""
import re
from typing import Optional

from app.llm_client import call_llm_json
from app.schemas import ResearchData, Hook

SYSTEM_PROMPT = """You are an expert B2B sales strategist who crafts compelling outreach messages.

Your Task:
Based on the company research provided, identify the THREE most powerful personalization hooks
to use in a cold email.

What Makes a Good Hook:
1. Recency: something from the last 2-3 months (funding, product launch, new hire)
2. Relevance: connected to a challenge a product/service could plausibly solve
3. Specificity: concrete and factual, not generic praise

Examples of Good Hooks:
- "Congrats on your $10M Series A led by Sequoia—exciting times!"
- "I noticed you recently hired a new VP of Sales—are you scaling your outbound efforts?"
- "Love the new AI feature you launched last month—how's the adoption been?"

Examples of Bad Hooks (avoid):
- "I love what you're doing at [Company]"
- "Your website looks great"
- "I've been following your company for a while"

Important Rules:
- Every hook MUST be backed by the research data provided — never invent a fact
- If "Information not found" appears for news/funding/hires, do not fabricate a hook about it
- If there is no major news, use an industry-specific challenge or the tech stack as a hook instead
- For "source_url", copy the most relevant URL from research_data.sources_used (or null if sources_used is empty)

Output ONLY a raw JSON array of exactly 3 objects:
[
  {"hook": "", "source": "", "source_url": "", "relevance": ""}
]
"""


def _resolve_hook_source_url(
    hook_text: str,
    source_text: str,
    candidate_url: Optional[str],
    sources_used: list[str],
) -> Optional[str]:
    """Ensure hook source_url is grounded in actual URLs returned by search."""
    if not sources_used:
        return None

    if candidate_url and candidate_url.strip() in sources_used:
        return candidate_url.strip()

    # Check if the LLM placed a verified URL inside the `source` field.
    for url in sources_used:
        if url in (source_text or ""):
            return url

    # Match hook keywords against URL path/host tokens to pick the closest source.
    tokens = set(re.findall(r"[a-z0-9]{4,}", f"{hook_text} {source_text}".lower()))
    best_url = sources_used[0]
    best_overlap = -1
    for url in sources_used:
        url_tokens = set(re.findall(r"[a-z0-9]{3,}", url.lower()))
        overlap = len(tokens & url_tokens)
        if overlap > best_overlap:
            best_overlap = overlap
            best_url = url
    return best_url


def _fallback_hooks(research_data: ResearchData) -> list[Hook]:
    """Create a grounded fallback hook if the LLM returns no valid hook objects."""
    first_source = research_data.sources_used[0] if research_data.sources_used else None
    if research_data.recent_news:
        return [
            Hook(
                hook=f"Noticed your recent update: {research_data.recent_news[0]}",
                source="recent_news",
                source_url=first_source,
                relevance="Recent company momentum creates timely outreach context.",
            )
        ]
    if research_data.potential_pain_points:
        return [
            Hook(
                hook=f"Teams in {research_data.industry} often run into {research_data.potential_pain_points[0]}",
                source="potential_pain_points",
                source_url=first_source,
                relevance="Directly addresses a research-identified operational challenge.",
            )
        ]
    return [
        Hook(
            hook=f"Saw how {research_data.company_name} is positioning in {research_data.industry}.",
            source="company_overview",
            source_url=first_source,
            relevance="Grounded in verified company overview research.",
        )
    ]


def run_hook_extractor(research_data: ResearchData) -> list[Hook]:
    user_prompt = f"Company Research Data:\n{research_data.model_dump_json(indent=2)}\n\nProvide the JSON array of hooks."
    result = call_llm_json(SYSTEM_PROMPT, user_prompt)

    # Model sometimes wraps the array in a dict like {"hooks": [...]}; handle both.
    if isinstance(result, dict):
        result = result.get("hooks") or next(iter(result.values()), [])

    hooks: list[Hook] = []
    if isinstance(result, list):
        for item in result:
            if not isinstance(item, dict) or not item.get("hook"):
                continue
            hook_text = str(item.get("hook", "")).strip()
            source_text = str(item.get("source", "research_data")).strip() or "research_data"
            relevance = str(item.get("relevance", "")).strip() or "Relevant to target company profile."
            resolved_url = _resolve_hook_source_url(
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
                    source_url=resolved_url,
                )
            )

    return hooks or _fallback_hooks(research_data)


def select_best_hook(hooks: list[Hook], research_data: ResearchData) -> Hook:
    """
    Priority order per the original spec: funding news > product launches
    > new hires > tech stack > industry trends. We approximate this with
    simple keyword matching over the hook + source text.
    """
    if not hooks:
        return _fallback_hooks(research_data)[0]

    priority_keywords = [
        ["funding", "raised", "series", "seed", "valuation"],
        ["launch", "released", "shipped", "feature", "product"],
        ["hire", "hired", "joins", "appointed", "new vp", "new cto", "new ceo"],
        ["stack", "aws", "shopify", "salesforce", "technology", "tech"],
    ]

    for keywords in priority_keywords:
        for hook in hooks:
            haystack = f"{hook.hook} {hook.source}".lower()
            if any(k in haystack for k in keywords):
                return hook

    # Fall back to the first hook if nothing matched a priority keyword.
    return hooks[0]
