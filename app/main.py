import csv
import io
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse

from app.config import validate_settings
from app.schemas import (
    BatchResponse,
    BatchRow,
    DashboardStats,
    GenerateEmailRequest,
    GenerateEmailResponse,
    LeadHistoryEntry,
    normalize_company_url,
    normalize_tone,
)
from app.db import (
    RateLimitExceeded,
    delete_email_record,
    get_dashboard_stats,
    get_email_record,
    init_db,
    list_lead_history,
    list_log,
    remove_from_log,
)
from app.agents.orchestrator import AlreadyProcessedError, generate_cold_email


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="OutreachIQ",
    description="Multi-agent pipeline that researches a company, scores lead fit, "
    "and generates a personalized, self-reviewed cold email.",
    version="1.1.0",
    lifespan=lifespan,
)


@app.get("/health")
def health():
    problems = validate_settings()
    return {"status": "ok" if not problems else "misconfigured", "issues": problems}


@app.post("/generate-email", response_model=GenerateEmailResponse)
def generate_email(payload: GenerateEmailRequest):
    try:
        return generate_cold_email(
            payload.company_name,
            payload.company_url,
            tone=payload.tone,
            target_industry=payload.target_industry,
        )
    except AlreadyProcessedError as e:
        return JSONResponse(
            status_code=409,
            content={
                "error": "This company and tone combination has already been processed.",
                "existing_record": e.existing,
                "hint": f"DELETE /sent-log/{payload.company_name} to re-run intentionally, or choose another tone.",
            },
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except RateLimitExceeded as e:
        raise HTTPException(status_code=429, detail=str(e))
    except RuntimeError as e:
        # Missing API keys, etc.
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Pipeline error: {e}")


@app.post("/generate-emails-batch", response_model=BatchResponse)
def generate_emails_batch(
    file: UploadFile = File(...),
    tone: str = Query(default="professional", description="Email tone: professional, friendly, or persuasive"),
    target_industry: Optional[str] = Query(default=None, description="Optional target industry for lead scoring"),
):
    """
    Accepts a CSV with columns `company_name,company_url` and runs the full
    pipeline for every row. One failed or duplicate row never aborts the batch —
    each row's outcome is reported individually.
    """
    try:
        resolved_tone = normalize_tone(tone)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

    try:
        raw = file.file.read().decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="Uploaded file must be UTF-8 encoded CSV.")

    reader = csv.DictReader(io.StringIO(raw))

    if reader.fieldnames is None or "company_name" not in reader.fieldnames or "company_url" not in reader.fieldnames:
        raise HTTPException(
            status_code=400,
            detail="CSV must have 'company_name' and 'company_url' columns.",
        )

    results: list[BatchRow] = []
    for row in reader:
        company_name = (row.get("company_name") or "").strip()
        company_url = (row.get("company_url") or "").strip()
        row_tone_raw = (row.get("tone") or "").strip()

        if not company_name or not company_url:
            results.append(BatchRow(
                company_name=company_name or "(missing)",
                company_url=company_url or "(missing)",
                status="failed",
                error="Missing company_name or company_url",
            ))
            continue

        try:
            row_tone = normalize_tone(row_tone_raw) if row_tone_raw else resolved_tone
            normalized_url = normalize_company_url(company_url)
        except ValueError as e:
            results.append(BatchRow(
                company_name=company_name,
                company_url=company_url,
                status="failed",
                error=str(e),
            ))
            continue

        try:
            result = generate_cold_email(
                company_name,
                normalized_url,
                tone=row_tone,
                target_industry=target_industry,
            )
            results.append(BatchRow(
                company_name=company_name,
                company_url=normalized_url,
                status="success",
                tone=result.tone,
                subject_line=result.subject_line,
                email_body=result.email_body,
                review_status=result.review_status,
                lead_score=result.lead_score.score,
                score_explanation=result.lead_score.explanation,
                selected_hook=result.selected_hook,
                selected_hook_source_url=result.selected_hook_source_url,
                sources_used=result.sources_used,
                processing_time_seconds=result.processing_time_seconds,
            ))
        except AlreadyProcessedError as e:
            results.append(BatchRow(
                company_name=company_name,
                company_url=normalized_url,
                status="skipped_duplicate",
                tone=row_tone,
                subject_line=e.existing.get("subject_line"),
                email_body=e.existing.get("email_body"),
                lead_score=e.existing.get("lead_score"),
            ))
        except RateLimitExceeded as e:
            results.append(BatchRow(
                company_name=company_name,
                company_url=normalized_url,
                status="rate_limited",
                tone=row_tone,
                error=str(e),
            ))
        except Exception as e:
            results.append(BatchRow(
                company_name=company_name,
                company_url=normalized_url,
                status="failed",
                tone=row_tone,
                error=str(e),
            ))

    return BatchResponse(
        total_companies=len(results),
        succeeded=sum(1 for r in results if r.status == "success"),
        skipped_duplicates=sum(1 for r in results if r.status == "skipped_duplicate"),
        rate_limited=sum(1 for r in results if r.status == "rate_limited"),
        failed=sum(1 for r in results if r.status == "failed"),
        results=results,
    )


@app.get("/stats", response_model=DashboardStats)
def get_stats(recent_limit: int = Query(default=10, ge=1, le=50)):
    return get_dashboard_stats(recent_limit=recent_limit)


@app.get("/leads", response_model=list[LeadHistoryEntry])
def list_leads(
    limit: int = Query(default=100, ge=1, le=500),
    company_name: Optional[str] = Query(default=None),
):
    return list_lead_history(limit=limit, company_name=company_name)


@app.get("/leads/export")
def export_leads_csv(company_name: Optional[str] = Query(default=None)):
    rows = list_lead_history(limit=1000, company_name=company_name)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "id",
        "company_name",
        "company_url",
        "tone",
        "lead_score",
        "score_tier",
        "score_explanation",
        "subject_line",
        "email_body",
        "selected_hook",
        "selected_hook_source_url",
        "sources_used",
        "review_status",
        "created_at",
    ])
    for r in rows:
        writer.writerow([
            r["id"],
            r["company_name"],
            r["company_url"],
            r["tone"],
            r["lead_score"],
            r["score_tier"],
            r["score_explanation"],
            r["subject_line"],
            r["email_body"],
            r["selected_hook"],
            r.get("selected_hook_source_url") or "",
            "; ".join(r.get("sources_used") or []),
            r["review_status"],
            r["created_at"],
        ])
    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=outreachiq_emails.csv"},
    )


@app.get("/leads/{record_id}", response_model=LeadHistoryEntry)
def get_lead_detail(record_id: int):
    record = get_email_record(record_id)
    if not record:
        raise HTTPException(status_code=404, detail=f"Lead record {record_id} not found")
    return record


@app.delete("/leads/{record_id}")
def delete_lead_record(record_id: int):
    deleted = delete_email_record(record_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Lead record {record_id} not found")
    return {"deleted_id": record_id}


@app.get("/sent-log")
def get_sent_log():
    return {"companies": list_log()}


@app.delete("/sent-log/{company_name}")
def delete_from_log(company_name: str):
    removed = remove_from_log(company_name)
    if not removed:
        raise HTTPException(status_code=404, detail=f"{company_name} not found in log")
    return {"removed": company_name}
