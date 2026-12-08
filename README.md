# OutreachIQ — Multi-Agent B2B Sales Email Generator

An AI multi-agent pipeline that researches a company and produces a highly personalized,
review-passed cold outreach email. Built around 5 cooperating agents:

1. **Research Agent** — pulls live web data via Tavily and structures it as JSON
2. **Hook Extractor Agent** — finds the 3 strongest personalization angles and links them to supporting source URLs
3. **Email Writer Agent** — drafts a short (≤4 sentence) cold email in `Professional`, `Friendly`, or `Persuasive` tone
4. **Email Reviewer Agent** — grades the draft against pass/fail quality, tone, and factual grounding criteria and rewrites failures (up to 3 attempts)
5. **Orchestrator** — chains the agents, computes an evidence-backed 0–100 lead score, enforces deduplication & rate limiting, and persists lead/email history

## Stack

- **FastAPI** — HTTP service
- **Groq** (`llama-3.3-70b-versatile` by default) — LLM inference for the 4 AI agents
- **Tavily** — live web search API for the Research Agent
- **SQLite** — local persistence (`sent_log.db`) for deduplication, lead scoring, and email history
- **Streamlit** — interactive dashboard, single/batch generation, history viewer, and CSV export

## Features

- **Evidence-Backed Lead Scoring (0–100):** Scores companies across Industry Relevance (0–25), Company Info (0–25), Business Fit (0–25), and Research Depth (0–25), with a clear explanation and no arbitrary scores when research is missing.
- **Multiple Email Tones:** Generate `Professional`, `Friendly`, or `Persuasive` outreach emails while keeping the existing writer/reviewer flow.
- **Research Source Citations:** Displays Tavily source URLs, connects extracted hooks to supporting source URLs, and instructs the writer/reviewer to avoid unsupported claims.
- **Lead & Email History:** Saves researched companies, scores, hooks, and generated emails in SQLite; supports viewing past emails, deleting individual records or whole companies, and preventing duplicates by company name and normalized domain.
- **Batch CSV Processing & Export:** Upload a CSV (`company_name,company_url` plus optional `tone`), view per-row status and scores, and download results as CSV.
- **Dashboard Metrics:** Displays total companies researched, total emails generated, average lead score, recent leads, and full searchable history.

## Setup

```bash
git clone https://github.com/pranav2004-ops/OutreachIQ.git
cd OutreachIQ
python -m venv venv
# Windows PowerShell:
.\venv\Scripts\Activate.ps1
# macOS/Linux:
# source venv/bin/activate
pip install -r requirements.txt
copy .env.example .env   # or cp .env.example .env
# fill in GROQ_API_KEY and TAVILY_API_KEY in .env
```

Get API keys:
- Groq: https://console.groq.com/keys
- Tavily: https://app.tavily.com

## Run

### FastAPI backend

```bash
uvicorn app.main:app --reload
```

### Streamlit UI

```bash
streamlit run app_ui.py
```

### Tests

Offline unit & API tests (mocked Groq/Tavily):

```bash
pytest -v
```

Live end-to-end Webflow check (requires valid `.env` keys):

```bash
python tests/test_example.py
```

## API Endpoints

### `GET /health`
Checks whether `GROQ_API_KEY` and `TAVILY_API_KEY` are configured.

### `POST /generate-email`
**Body:**
```json
{
  "company_name": "Webflow",
  "company_url": "https://webflow.com",
  "tone": "professional",
  "target_industry": "B2B SaaS"
}
```
`tone` (`professional` | `friendly` | `persuasive`) and `target_industry` are optional.
Returns `subject_line`, `email_body`, `tone`, `hooks_considered`, `hooks_detail` (with `source_url`), `selected_hook`, `selected_hook_source_url`, `review_status`, `review_feedback`, `sources_used`, `research_data`, `lead_score` (`score`, `tier`, `explanation`, `breakdown`), `lead_id`, and `processing_time_seconds`.
Returns `409 Conflict` if the same company/domain + tone was already generated.

### `POST /generate-emails-batch?tone=professional`
Multipart CSV upload with `company_name,company_url` (and optional `tone` column). Returns per-row status (`success`, `skipped_duplicate`, `rate_limited`, `failed`), scores, and generated emails.

### `GET /stats`
Returns dashboard summary metrics (`total_companies_researched`, `total_emails_generated`, `average_lead_score`, `recent_leads`).

### `GET /leads`
Lists saved lead and email history (optional `?company_name=` filter and `?limit=`).

### `GET /leads/export`
Downloads saved generated emails and lead scores as `outreachiq_emails.csv`.

### `GET /leads/{record_id}`
Retrieves a single saved email and lead research record.

### `DELETE /leads/{record_id}`
Deletes a specific saved email record (and cleans up the company entry if no emails remain).

### `GET /sent-log`
Returns the legacy dedupe ledger (`sent_log`).

### `DELETE /sent-log/{company_name}`
Removes a company from the dedupe ledger and saved history so it can be re-run cleanly.

## How dedupe & rate limiting work

- Before running the pipeline, the orchestrator checks SQLite for the normalized company name or root domain + requested tone. Generating a different tone for an existing company reuses cached research without creating a duplicate company entry; repeating the same company/domain + tone returns `409 Conflict`.
- An in-memory sliding-window limiter caps requests per minute (`RATE_LIMIT_PER_MINUTE` in `.env`, default `10`).

## File structure

```
OutreachIQ/
├── app/
│   ├── main.py            FastAPI app + endpoints
│   ├── config.py          env var loading
│   ├── schemas.py         Pydantic models + URL/tone validation
│   ├── scoring.py         Evidence-backed 0-100 lead scoring
│   ├── llm_client.py      Groq wrapper with JSON extraction + retries
│   ├── search_client.py   Tavily wrapper for live company research
│   ├── db.py              SQLite lead history, dedupe, stats, and rate limiter
│   └── agents/
│       ├── research_agent.py
│       ├── hook_extractor.py
│       ├── email_writer.py
│       ├── email_reviewer.py
│       └── orchestrator.py
├── app_ui.py              Streamlit dashboard, batch CSV, and history UI
├── sample_companies.csv   Sample lead list for batch mode
├── tests/
│   ├── test_b2b_sales_agent.py  Offline unit & API tests
│   └── test_example.py          Live Webflow end-to-end script
├── LICENSE
├── requirements.txt
├── .env.example
└── README.md
```
