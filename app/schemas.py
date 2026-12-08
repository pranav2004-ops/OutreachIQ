"""
Pydantic models — one per agent's input/output, plus the final API contract.
Keeping these explicit (rather than passing raw dicts between agents) makes
each agent's expected shape self-documenting and catches malformed LLM output early.
"""
from typing import Literal, Optional
from urllib.parse import urlparse
from pydantic import BaseModel, Field, field_validator


EmailTone = Literal["professional", "friendly", "persuasive"]
VALID_TONES: tuple[str, ...] = ("professional", "friendly", "persuasive")


def normalize_tone(value: Optional[str]) -> EmailTone:
    """Normalize tone labels case-insensitively and validate allowed values."""
    if value is None or not str(value).strip():
        return "professional"
    cleaned = str(value).strip().lower()
    if cleaned not in VALID_TONES:
        raise ValueError(f"Unsupported tone '{value}'. Choose one of: {', '.join(VALID_TONES)}.")
    return cleaned  # type: ignore[return-value]


def normalize_company_url(value: str) -> str:
    """Validate and normalize a company URL (adding https:// when omitted)."""
    raw = (value or "").strip()
    if not raw:
        raise ValueError("company_url must not be empty.")
    if any(ch.isspace() for ch in raw):
        raise ValueError("company_url must not contain spaces.")

    candidate = raw if "://" in raw else f"https://{raw}"
    parsed = urlparse(candidate)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("company_url must use http or https.")
    if not parsed.netloc or "." not in parsed.netloc:
        raise ValueError("company_url must include a valid domain (e.g. https://webflow.com).")
    return candidate


def extract_domain(url: str) -> str:
    """Extract normalized root host (without www.) for deduplication and search."""
    try:
        normalized = normalize_company_url(url)
        host = urlparse(normalized).netloc.lower()
        if ":" in host:
            host = host.split(":", 1)[0]
        if host.startswith("www."):
            host = host[4:]
        return host
    except ValueError:
        return (url or "").strip().lower()


class GenerateEmailRequest(BaseModel):
    company_name: str = Field(..., min_length=1)
    company_url: str = Field(..., min_length=1)
    tone: EmailTone = "professional"
    target_industry: Optional[str] = None

    @field_validator("company_name")
    @classmethod
    def validate_company_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("company_name must not be empty.")
        return cleaned

    @field_validator("company_url")
    @classmethod
    def validate_company_url(cls, v: str) -> str:
        return normalize_company_url(v)

    @field_validator("tone", mode="before")
    @classmethod
    def validate_tone(cls, v: Optional[str]) -> EmailTone:
        return normalize_tone(v)


class DecisionMaker(BaseModel):
    name: str = "Information not found"
    title: str = "Information not found"
    linkedin_url: Optional[str] = None

    @field_validator("name", "title", mode="before")
    @classmethod
    def coerce_missing_text(cls, v: Optional[str]) -> str:
        if v is None or not str(v).strip():
            return "Information not found"
        return str(v).strip()


class ResearchData(BaseModel):
    company_name: str
    industry: str = "Information not found"
    description: str = "Information not found"
    employee_count: str = "Information not found"
    funding: str = "Information not found"
    recent_news: list[str] = Field(default_factory=list)
    tech_stack: list[str] = Field(default_factory=list)
    potential_pain_points: list[str] = Field(default_factory=list)
    key_decision_makers: list[DecisionMaker] = Field(default_factory=list)
    sources_used: list[str] = Field(default_factory=list)  # URLs actually returned by search — for traceability

    @field_validator("industry", "description", "employee_count", "funding", mode="before")
    @classmethod
    def coerce_missing_fields(cls, v: Optional[str]) -> str:
        if v is None or not str(v).strip():
            return "Information not found"
        return str(v).strip()

    @field_validator(
        "recent_news",
        "tech_stack",
        "potential_pain_points",
        "key_decision_makers",
        "sources_used",
        mode="before",
    )
    @classmethod
    def coerce_none_lists(cls, v):
        return [] if v is None else v


class Hook(BaseModel):
    hook: str
    source: str
    relevance: str
    source_url: Optional[str] = None


class LeadScore(BaseModel):
    score: int = Field(..., ge=0, le=100)
    tier: str
    explanation: str
    breakdown: dict[str, int] = Field(default_factory=dict)


class DraftEmail(BaseModel):
    subject_line: str
    email_body: str


class ReviewResult(BaseModel):
    review_result: str  # "PASS" or "FAIL"
    feedback: list[str] = Field(default_factory=list)
    final_email: DraftEmail

    @field_validator("review_result", mode="before")
    @classmethod
    def normalize_review_result(cls, v: str) -> str:
        return (v or "FAIL").strip().upper()

    @field_validator("feedback", mode="before")
    @classmethod
    def coerce_feedback(cls, v):
        return [] if v is None else v


class GenerateEmailResponse(BaseModel):
    subject_line: str
    email_body: str
    tone: EmailTone = "professional"
    hooks_considered: list[str]
    hooks_detail: list[Hook] = Field(default_factory=list)
    selected_hook: str
    selected_hook_source_url: Optional[str] = None
    review_status: str
    review_feedback: list[str]
    sources_used: list[str]
    research_data: ResearchData
    lead_score: LeadScore
    lead_id: Optional[int] = None
    processing_time_seconds: float = 0.0


class BatchRow(BaseModel):
    company_name: str
    company_url: str
    status: str  # "success", "skipped_duplicate", "failed", "rate_limited"
    tone: Optional[EmailTone] = None
    subject_line: Optional[str] = None
    email_body: Optional[str] = None
    review_status: Optional[str] = None
    lead_score: Optional[int] = None
    score_explanation: Optional[str] = None
    selected_hook: Optional[str] = None
    selected_hook_source_url: Optional[str] = None
    sources_used: list[str] = Field(default_factory=list)
    error: Optional[str] = None
    processing_time_seconds: float = 0.0


class BatchResponse(BaseModel):
    total_companies: int
    succeeded: int
    skipped_duplicates: int
    rate_limited: int = 0
    failed: int
    results: list[BatchRow]


class LeadHistoryEntry(BaseModel):
    id: int
    company_name: str
    company_url: str
    domain: str
    tone: EmailTone
    subject_line: str
    email_body: str
    selected_hook: str
    selected_hook_source_url: Optional[str] = None
    hooks_detail: list[Hook] = Field(default_factory=list)
    review_status: str
    review_feedback: list[str] = Field(default_factory=list)
    sources_used: list[str] = Field(default_factory=list)
    lead_score: int
    score_tier: str
    score_explanation: str
    research_data: Optional[ResearchData] = None
    processing_time_seconds: float = 0.0
    created_at: str


class DashboardStats(BaseModel):
    total_companies_researched: int
    total_emails_generated: int
    average_lead_score: float
    recent_leads: list[LeadHistoryEntry] = Field(default_factory=list)
