"""
Tavily web search client for gathering verifiable company intelligence.
"""
from datetime import datetime
from tavily import TavilyClient

from app.config import settings
from app.schemas import extract_domain

_tavily_client: TavilyClient | None = None


def _get_client() -> TavilyClient:
    global _tavily_client
    if _tavily_client is None:
        if not settings.TAVILY_API_KEY.strip():
            raise RuntimeError(
                "TAVILY_API_KEY is not configured. Add it to your .env file "
                "(https://app.tavily.com)."
            )
        _tavily_client = TavilyClient(api_key=settings.TAVILY_API_KEY)
    return _tavily_client


def search_company(company_name: str, company_url: str) -> tuple[str, list[str]]:
    """
    Execute targeted Tavily queries for company profile, news, tech stack,
    and leadership, returning combined snippet text and deduplicated source URLs.
    """
    client = _get_client()
    year = datetime.now().year
    domain = extract_domain(company_url)

    queries = [
        f"{company_name} {domain} company overview headcount funding",
        f"{company_name} product launch announcement funding {year}",
        f"{company_name} engineering blog architecture tech stack",
        f"{company_name} executive leadership CEO CTO VP",
    ]

    snippets: list[str] = []
    sources: list[str] = []
    seen_urls: set[str] = set()

    for query in queries:
        try:
            response = client.search(
                query=query,
                search_depth="basic",
                max_results=4,
                include_domains=None,
            )
        except Exception as exc:
            snippets.append(f"[Query error for '{query}': {exc}]")
            continue

        for item in response.get("results", []):
            url = (item.get("url") or "").strip()
            title = (item.get("title") or "").strip()
            body = (item.get("content") or "").strip()
            if url and url not in seen_urls:
                seen_urls.add(url)
                sources.append(url)
            if body or url:
                snippets.append(f"SOURCE: {title}\nURL: {url}\n{body}\n")

    combined = (
        "\n---\n".join(snippets)
        if snippets
        else f"No external search results found. Provided company URL: {company_url}."
    )
    return combined, sources
