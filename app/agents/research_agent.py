"""
Research Agent: collects live web search results and extracts structured company intelligence.
"""
from app.llm_client import call_llm_json
from app.schemas import DecisionMaker, ResearchData
from app.search_client import search_company

SYSTEM_PROMPT = """You are a B2B market research analyst.

Given a company name, website URL, and live search snippets, extract structured intelligence
covering:
1. Company profile (official name, industry, concise description, employee count, funding stage)
2. Recent news (product launches, funding rounds, partnerships, key leadership hires)
3. Technology stack (tools, cloud platforms, frameworks explicitly mentioned)
4. Likely operational pain points grounded in the company's industry and updates
5. Key decision makers (name, title, LinkedIn URL if present)

Strict Grounding Rules:
- Rely ONLY on facts explicitly stated in the search snippets.
- If a scalar field is absent from the snippets, set it to exactly "Information not found".
- Never fabricate executives, funding figures, dates, or technologies.

Return ONLY a valid JSON object matching this schema:
{
  "company_name": "",
  "industry": "",
  "description": "",
  "employee_count": "",
  "funding": "",
  "recent_news": [],
  "tech_stack": [],
  "potential_pain_points": [],
  "key_decision_makers": [{"name": "", "title": "", "linkedin_url": null}]
}
"""


def run_research_agent(company_name: str, company_url: str) -> ResearchData:
    """Gather Tavily search results and normalize them into ResearchData."""
    search_text, sources = search_company(company_name, company_url)

    user_prompt = (
        f"Company Name: {company_name}\n"
        f"Company URL: {company_url}\n\n"
        f"Web Search Snippets:\n{search_text}\n\n"
        "Return the structured JSON object."
    )

    raw_payload = call_llm_json(SYSTEM_PROMPT, user_prompt)
    payload = raw_payload if isinstance(raw_payload, dict) else {}

    raw_leaders = payload.get("key_decision_makers") or []
    leaders: list[DecisionMaker] = []
    if isinstance(raw_leaders, list):
        for entry in raw_leaders:
            if isinstance(entry, dict):
                leaders.append(DecisionMaker(**entry))
            elif isinstance(entry, str) and entry.strip():
                leaders.append(DecisionMaker(name=entry.strip()))

    payload["company_name"] = payload.get("company_name") or company_name
    payload["key_decision_makers"] = leaders
    payload["sources_used"] = sources

    return ResearchData(**payload)
