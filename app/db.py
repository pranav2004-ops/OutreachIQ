"""
SQLite persistence for deduplication, lead history, generated emails,
dashboard metrics, and an in-memory sliding-window rate limiter.
"""
import json
import sqlite3
import threading
import time
from typing import Optional

from app.config import settings
from app.schemas import Hook, LeadScore, ResearchData, extract_domain

_lock = threading.Lock()
_request_timestamps: list[float] = []


def _get_conn():
    conn = sqlite3.connect(settings.SENT_LOG_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with _get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sent_log (
                company_name_lower TEXT PRIMARY KEY,
                company_name TEXT,
                company_url TEXT,
                subject_line TEXT,
                created_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_name_lower TEXT NOT NULL,
                company_name TEXT NOT NULL,
                company_url TEXT NOT NULL,
                domain TEXT NOT NULL,
                industry TEXT NOT NULL DEFAULT 'Information not found',
                lead_score INTEGER NOT NULL DEFAULT 0,
                score_tier TEXT NOT NULL DEFAULT 'Low',
                score_explanation TEXT NOT NULL DEFAULT '',
                sources_json TEXT NOT NULL DEFAULT '[]',
                research_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_leads_company_lower ON leads(company_name_lower)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_leads_domain ON leads(domain)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS generated_emails (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lead_id INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
                company_name TEXT NOT NULL,
                company_name_lower TEXT NOT NULL,
                company_url TEXT NOT NULL,
                domain TEXT NOT NULL,
                tone TEXT NOT NULL DEFAULT 'professional',
                subject_line TEXT NOT NULL,
                email_body TEXT NOT NULL,
                selected_hook TEXT NOT NULL DEFAULT '',
                selected_hook_source_url TEXT,
                hooks_json TEXT NOT NULL DEFAULT '[]',
                review_status TEXT NOT NULL DEFAULT '',
                review_feedback_json TEXT NOT NULL DEFAULT '[]',
                sources_json TEXT NOT NULL DEFAULT '[]',
                lead_score INTEGER NOT NULL DEFAULT 0,
                score_tier TEXT NOT NULL DEFAULT 'Low',
                score_explanation TEXT NOT NULL DEFAULT '',
                research_json TEXT NOT NULL DEFAULT '{}',
                processing_time_seconds REAL NOT NULL DEFAULT 0.0,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_emails_company_tone ON generated_emails(company_name_lower, tone)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_emails_domain_tone ON generated_emails(domain, tone)"
        )


def _row_to_history_dict(row: sqlite3.Row) -> dict:
    raw = dict(row)
    hooks = json.loads(raw.pop("hooks_json", "[]") or "[]")
    review_feedback = json.loads(raw.pop("review_feedback_json", "[]") or "[]")
    sources_used = json.loads(raw.pop("sources_json", "[]") or "[]")
    research_raw = json.loads(raw.pop("research_json", "{}") or "{}")
    raw["hooks_detail"] = hooks
    raw["review_feedback"] = review_feedback
    raw["sources_used"] = sources_used
    raw["research_data"] = research_raw if research_raw else None
    return raw


def has_been_processed(
    company_name: str,
    company_url: str = "",
    tone: Optional[str] = None,
) -> dict | None:
    """
    Check whether a company (by case-insensitive name or normalized domain)
    has already been processed. When `tone` is given, only treats the same
    company + tone combination as a duplicate (while also honoring legacy
    `sent_log` rows that have no corresponding `generated_emails` entry).
    """
    name_lower = company_name.strip().lower()
    domain = extract_domain(company_url) if company_url else ""

    with _get_conn() as conn:
        if tone:
            row = conn.execute(
                """
                SELECT * FROM generated_emails
                WHERE (company_name_lower = ? OR (? != '' AND domain = ?))
                  AND tone = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (name_lower, domain, domain, tone.strip().lower()),
            ).fetchone()
            if row:
                return _row_to_history_dict(row)

            # Honor legacy sent_log-only entries when no generated_emails row exists yet.
            any_email = conn.execute(
                "SELECT 1 FROM generated_emails WHERE company_name_lower = ? LIMIT 1",
                (name_lower,),
            ).fetchone()
            if not any_email:
                legacy = conn.execute(
                    "SELECT * FROM sent_log WHERE company_name_lower = ?",
                    (name_lower,),
                ).fetchone()
                if legacy:
                    return dict(legacy)
            return None

        row = conn.execute(
            """
            SELECT * FROM generated_emails
            WHERE company_name_lower = ? OR (? != '' AND domain = ?)
            ORDER BY id DESC
            LIMIT 1
            """,
            (name_lower, domain, domain),
        ).fetchone()
        if row:
            return _row_to_history_dict(row)

        legacy = conn.execute(
            "SELECT * FROM sent_log WHERE company_name_lower = ?",
            (name_lower,),
        ).fetchone()
        return dict(legacy) if legacy else None


def get_saved_lead(company_name: str, company_url: str = "") -> dict | None:
    """Return an existing lead record (with cached research) if present."""
    name_lower = company_name.strip().lower()
    domain = extract_domain(company_url) if company_url else ""
    with _get_conn() as conn:
        row = conn.execute(
            """
            SELECT * FROM leads
            WHERE company_name_lower = ? OR (? != '' AND domain = ?)
            ORDER BY id DESC
            LIMIT 1
            """,
            (name_lower, domain, domain),
        ).fetchone()
        return dict(row) if row else None


def record_processed(company_name: str, company_url: str, subject_line: str):
    """Legacy helper kept for backward compatibility with existing callers/tests."""
    with _get_conn() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO sent_log
                (company_name_lower, company_name, company_url, subject_line, created_at)
            VALUES (?, ?, ?, ?, datetime('now'))
            """,
            (company_name.strip().lower(), company_name, company_url, subject_line),
        )


def save_lead_and_email(
    *,
    company_name: str,
    company_url: str,
    tone: str,
    subject_line: str,
    email_body: str,
    selected_hook: str,
    selected_hook_source_url: Optional[str],
    hooks: list[Hook],
    review_status: str,
    review_feedback: list[str],
    research_data: ResearchData,
    lead_score: LeadScore,
    processing_time_seconds: float,
) -> int:
    """Upsert lead research and insert the generated email into history."""
    name_lower = company_name.strip().lower()
    domain = extract_domain(company_url)
    hooks_json = json.dumps([h.model_dump() for h in hooks])
    feedback_json = json.dumps(review_feedback)
    sources_json = json.dumps(research_data.sources_used)
    research_json = research_data.model_dump_json()

    with _get_conn() as conn:
        existing_lead = conn.execute(
            """
            SELECT id FROM leads
            WHERE company_name_lower = ? OR (? != '' AND domain = ?)
            ORDER BY id DESC
            LIMIT 1
            """,
            (name_lower, domain, domain),
        ).fetchone()

        if existing_lead:
            lead_id = int(existing_lead["id"])
            conn.execute(
                """
                UPDATE leads
                SET company_name = ?,
                    company_url = ?,
                    domain = ?,
                    industry = ?,
                    lead_score = ?,
                    score_tier = ?,
                    score_explanation = ?,
                    sources_json = ?,
                    research_json = ?,
                    updated_at = datetime('now')
                WHERE id = ?
                """,
                (
                    company_name,
                    company_url,
                    domain,
                    research_data.industry,
                    lead_score.score,
                    lead_score.tier,
                    lead_score.explanation,
                    sources_json,
                    research_json,
                    lead_id,
                ),
            )
        else:
            cur = conn.execute(
                """
                INSERT INTO leads (
                    company_name_lower, company_name, company_url, domain,
                    industry, lead_score, score_tier, score_explanation,
                    sources_json, research_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))
                """,
                (
                    name_lower,
                    company_name,
                    company_url,
                    domain,
                    research_data.industry,
                    lead_score.score,
                    lead_score.tier,
                    lead_score.explanation,
                    sources_json,
                    research_json,
                ),
            )
            lead_id = int(cur.lastrowid)

        email_cur = conn.execute(
            """
            INSERT INTO generated_emails (
                lead_id, company_name, company_name_lower, company_url, domain,
                tone, subject_line, email_body, selected_hook, selected_hook_source_url,
                hooks_json, review_status, review_feedback_json, sources_json,
                lead_score, score_tier, score_explanation, research_json,
                processing_time_seconds, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
            """,
            (
                lead_id,
                company_name,
                name_lower,
                company_url,
                domain,
                tone,
                subject_line,
                email_body,
                selected_hook,
                selected_hook_source_url,
                hooks_json,
                review_status,
                feedback_json,
                sources_json,
                lead_score.score,
                lead_score.tier,
                lead_score.explanation,
                research_json,
                processing_time_seconds,
            ),
        )
        record_id = int(email_cur.lastrowid)

        conn.execute(
            """
            INSERT OR REPLACE INTO sent_log
                (company_name_lower, company_name, company_url, subject_line, created_at)
            VALUES (?, ?, ?, ?, datetime('now'))
            """,
            (name_lower, company_name, company_url, subject_line),
        )
        return record_id


def remove_from_log(company_name: str) -> bool:
    name_lower = company_name.strip().lower()
    with _get_conn() as conn:
        cur_log = conn.execute(
            "DELETE FROM sent_log WHERE company_name_lower = ?",
            (name_lower,),
        )
        lead_rows = conn.execute(
            "SELECT id, domain FROM leads WHERE company_name_lower = ?",
            (name_lower,),
        ).fetchall()
        cur_emails = conn.execute(
            "DELETE FROM generated_emails WHERE company_name_lower = ?",
            (name_lower,),
        )
        cur_leads = conn.execute(
            "DELETE FROM leads WHERE company_name_lower = ?",
            (name_lower,),
        )
        for lead in lead_rows:
            if lead["domain"]:
                conn.execute(
                    "DELETE FROM sent_log WHERE LOWER(company_url) LIKE ?",
                    (f"%{lead['domain']}%",),
                )
        return (cur_log.rowcount + cur_emails.rowcount + cur_leads.rowcount) > 0


def delete_email_record(record_id: int) -> bool:
    """Delete a specific generated email record and clean up orphaned lead/sent_log rows."""
    with _get_conn() as conn:
        row = conn.execute(
            "SELECT lead_id, company_name_lower FROM generated_emails WHERE id = ?",
            (record_id,),
        ).fetchone()
        if not row:
            return False

        lead_id = row["lead_id"]
        company_name_lower = row["company_name_lower"]
        conn.execute("DELETE FROM generated_emails WHERE id = ?", (record_id,))

        remaining = conn.execute(
            "SELECT subject_line, created_at FROM generated_emails WHERE lead_id = ? ORDER BY id DESC LIMIT 1",
            (lead_id,),
        ).fetchone()
        if not remaining:
            conn.execute("DELETE FROM leads WHERE id = ?", (lead_id,))
            conn.execute(
                "DELETE FROM sent_log WHERE company_name_lower = ?",
                (company_name_lower,),
            )
        else:
            conn.execute(
                "UPDATE sent_log SET subject_line = ?, created_at = ? WHERE company_name_lower = ?",
                (remaining["subject_line"], remaining["created_at"], company_name_lower),
            )
        return True


def list_log() -> list[dict]:
    with _get_conn() as conn:
        rows = conn.execute("SELECT * FROM sent_log ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]


def list_lead_history(limit: int = 100, company_name: Optional[str] = None) -> list[dict]:
    with _get_conn() as conn:
        if company_name and company_name.strip():
            rows = conn.execute(
                """
                SELECT * FROM generated_emails
                WHERE company_name_lower = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (company_name.strip().lower(), limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM generated_emails ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [_row_to_history_dict(r) for r in rows]


def get_email_record(record_id: int) -> dict | None:
    with _get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM generated_emails WHERE id = ?",
            (record_id,),
        ).fetchone()
        return _row_to_history_dict(row) if row else None


def get_dashboard_stats(recent_limit: int = 10) -> dict:
    with _get_conn() as conn:
        companies_row = conn.execute("SELECT COUNT(*) AS cnt FROM leads").fetchone()
        emails_row = conn.execute("SELECT COUNT(*) AS cnt FROM generated_emails").fetchone()
        avg_row = conn.execute(
            "SELECT ROUND(COALESCE(AVG(lead_score), 0), 1) AS avg_score FROM leads"
        ).fetchone()
        recent_rows = conn.execute(
            "SELECT * FROM generated_emails ORDER BY id DESC LIMIT ?",
            (recent_limit,),
        ).fetchall()

        return {
            "total_companies_researched": int(companies_row["cnt"]) if companies_row else 0,
            "total_emails_generated": int(emails_row["cnt"]) if emails_row else 0,
            "average_lead_score": float(avg_row["avg_score"]) if avg_row else 0.0,
            "recent_leads": [_row_to_history_dict(r) for r in recent_rows],
        }


class RateLimitExceeded(Exception):
    pass


def check_rate_limit():
    """Simple sliding-window limiter: N requests per rolling 60s window."""
    with _lock:
        now = time.time()
        cutoff = now - 60
        while _request_timestamps and _request_timestamps[0] < cutoff:
            _request_timestamps.pop(0)

        if len(_request_timestamps) >= settings.RATE_LIMIT_PER_MINUTE:
            raise RateLimitExceeded(
                f"Rate limit of {settings.RATE_LIMIT_PER_MINUTE} requests/minute exceeded. "
                "Try again shortly."
            )
        _request_timestamps.append(now)
