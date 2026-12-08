"""
Streamlit UI for the B2B Sales Agent.

Run with:  streamlit run app_ui.py

Talks directly to the orchestrator and SQLite store (no need to run uvicorn separately).
"""
import csv
import io
import time

import streamlit as st

from app.config import validate_settings
from app.db import (
    RateLimitExceeded,
    delete_email_record,
    get_dashboard_stats,
    has_been_processed,
    init_db,
    list_lead_history,
    remove_from_log,
)
from app.schemas import VALID_TONES, normalize_company_url
from app.agents.orchestrator import AlreadyProcessedError, generate_cold_email

st.set_page_config(page_title="B2B Sales Agent", page_icon="✉️", layout="wide")
init_db()

TONE_LABELS = {
    "professional": "Professional",
    "friendly": "Friendly",
    "persuasive": "Persuasive",
}


def _results_to_csv_bytes(rows: list[dict]) -> bytes:
    """Serialize batch or history rows into downloadable UTF-8 CSV bytes."""
    buffer = io.StringIO()
    fieldnames = [
        "company_name",
        "company_url",
        "status",
        "tone",
        "lead_score",
        "score_explanation",
        "subject_line",
        "email_body",
        "selected_hook",
        "selected_hook_source_url",
        "sources_used",
        "review_status",
        "processing_time_seconds",
        "error",
    ]
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        sources = row.get("sources_used") or []
        if isinstance(sources, list):
            sources_str = "; ".join(sources)
        else:
            sources_str = str(sources)
        writer.writerow({
            "company_name": row.get("company_name", ""),
            "company_url": row.get("company_url", ""),
            "status": row.get("status", "success"),
            "tone": row.get("tone", ""),
            "lead_score": row.get("lead_score", ""),
            "score_explanation": row.get("score_explanation", ""),
            "subject_line": row.get("subject_line", ""),
            "email_body": row.get("email_body", ""),
            "selected_hook": row.get("selected_hook", ""),
            "selected_hook_source_url": row.get("selected_hook_source_url", ""),
            "sources_used": sources_str,
            "review_status": row.get("review_status", ""),
            "processing_time_seconds": row.get("processing_time_seconds", ""),
            "error": row.get("error", ""),
        })
    return buffer.getvalue().encode("utf-8")


st.title("✉️ B2B Sales Agent")
st.caption(
    "Researches companies live on the web, scores lead fit (0–100), extracts cited personalization "
    "hooks, drafts tailored cold emails, and self-reviews every draft before saving."
)

problems = validate_settings()
if problems:
    st.error("Missing configuration:\n\n" + "\n".join(f"- {p}" for p in problems))
    st.stop()

# --------------------------------------------------------------- Dashboard ---
stats = get_dashboard_stats(recent_limit=5)
m1, m2, m3 = st.columns(3)
m1.metric("Total Companies Researched", stats["total_companies_researched"])
m2.metric("Total Emails Generated", stats["total_emails_generated"])
m3.metric("Average Lead Score", f"{stats['average_lead_score']:.1f} / 100")

if stats["recent_leads"]:
    with st.expander("🕒 Recent Leads", expanded=False):
        recent_table = [
            {
                "Company": item["company_name"],
                "Tone": item["tone"].title(),
                "Lead Score": f"{item['lead_score']} ({item['score_tier']})",
                "Subject": item["subject_line"],
                "Review": item["review_status"],
                "Created": item["created_at"],
            }
            for item in stats["recent_leads"]
        ]
        st.dataframe(recent_table, use_container_width=True, hide_index=True)

tab_single, tab_batch, tab_history = st.tabs(
    ["Single Company", "Batch (CSV)", "Lead & Email History"]
)

# ---------------------------------------------------------------- Single ---
with tab_single:
    col1, col2 = st.columns(2)
    with col1:
        company_name = st.text_input("Company name", placeholder="Webflow")
    with col2:
        company_url = st.text_input("Company URL", placeholder="https://webflow.com")

    opt1, opt2 = st.columns(2)
    with opt1:
        selected_tone = st.selectbox(
            "Email tone",
            options=list(VALID_TONES),
            format_func=lambda t: TONE_LABELS[t],
            index=0,
        )
    with opt2:
        target_industry = st.text_input(
            "Target industry (optional, improves lead score relevance)",
            placeholder="e.g. B2B SaaS, Fintech, Developer Tools",
        )

    force_rerun = False
    existing = (
        has_been_processed(company_name, company_url, tone=selected_tone)
        if company_name
        else None
    )
    if existing:
        st.warning(
            f"'{company_name}' already has a '{TONE_LABELS[selected_tone]}' email "
            f"(created {existing.get('created_at', 'previously')}). "
            "You can choose a different tone or re-run below."
        )
        force_rerun = st.checkbox("Re-run anyway (replaces existing saved company record)")

    if st.button("Generate Email", type="primary", disabled=not (company_name and company_url)):
        try:
            normalized_url = normalize_company_url(company_url)
        except ValueError as e:
            st.error(f"Invalid URL: {e}")
            normalized_url = None

        if normalized_url:
            if existing and force_rerun:
                remove_from_log(company_name)

            with st.spinner("Researching company, scoring lead, drafting, and reviewing..."):
                try:
                    result = generate_cold_email(
                        company_name,
                        normalized_url,
                        tone=selected_tone,
                        target_industry=target_industry or None,
                    )
                except AlreadyProcessedError:
                    st.error("Already processed for this tone — check the box above or pick another tone.")
                    result = None
                except RateLimitExceeded as e:
                    st.error(str(e))
                    result = None
                except Exception as e:
                    st.error(f"Pipeline error: {e}")
                    result = None

            if result:
                st.success(
                    f"Done in {result.processing_time_seconds}s — {result.review_status} "
                    f"(Tone: {TONE_LABELS[result.tone]})"
                )

                score_col, info_col = st.columns([1, 3])
                with score_col:
                    st.metric(
                        "Lead Score",
                        f"{result.lead_score.score} / 100",
                        delta=result.lead_score.tier,
                    )
                with info_col:
                    st.info(result.lead_score.explanation)
                    bd = result.lead_score.breakdown
                    st.caption(
                        f"Breakdown — Industry Relevance: {bd.get('industry_relevance', 0)}/25 | "
                        f"Company Info: {bd.get('company_info', 0)}/25 | "
                        f"Business Fit: {bd.get('business_fit', 0)}/25 | "
                        f"Research Depth: {bd.get('research_depth', 0)}/25"
                    )

                st.subheader("📧 Final Email")
                st.text_input("Subject", value=result.subject_line, disabled=True)
                st.text_area("Body", value=result.email_body, height=150, disabled=True)

                with st.expander("🎯 Hooks considered & supporting sources", expanded=True):
                    hooks_to_show = result.hooks_detail or []
                    if hooks_to_show:
                        for h in hooks_to_show:
                            marker = "✅" if h.hook == result.selected_hook else "•"
                            st.markdown(f"{marker} **{h.hook}**")
                            citation = (
                                f"[Source]({h.source_url})"
                                if h.source_url
                                else f"Source field: `{h.source}`"
                            )
                            st.caption(f"Relevance: {h.relevance} | {citation}")
                    else:
                        for h_text in result.hooks_considered:
                            marker = "✅" if h_text == result.selected_hook else "•"
                            st.write(f"{marker} {h_text}")

                with st.expander("📚 Research source URLs"):
                    if result.sources_used:
                        for url in result.sources_used:
                            st.markdown(f"- [{url}]({url})")
                    else:
                        st.write("No external source URLs were returned for this query.")

                with st.expander("🔍 Structured research data"):
                    st.json(result.research_data.model_dump())

                if result.review_feedback:
                    with st.expander("🛠️ Review feedback (issues caught & fixed)"):
                        for f in result.review_feedback:
                            st.write(f"- {f}")

# ----------------------------------------------------------------- Batch ---
with tab_batch:
    st.write(
        "Upload a CSV with columns `company_name` and `company_url` "
        "(optional column: `tone`)."
    )
    b1, b2 = st.columns(2)
    with b1:
        batch_tone = st.selectbox(
            "Default email tone for batch",
            options=list(VALID_TONES),
            format_func=lambda t: TONE_LABELS[t],
            index=0,
            key="batch_tone",
        )
    with b2:
        batch_target_industry = st.text_input(
            "Target industry for batch scoring (optional)",
            placeholder="e.g. B2B SaaS",
            key="batch_target_industry",
        )

    uploaded = st.file_uploader("CSV file", type=["csv"])

    if uploaded and st.button("Run Batch", type="primary"):
        try:
            raw = uploaded.getvalue().decode("utf-8-sig")
        except UnicodeDecodeError:
            st.error("Could not decode file as UTF-8 CSV.")
            st.stop()

        dict_reader = csv.DictReader(io.StringIO(raw))
        if (
            not dict_reader.fieldnames
            or "company_name" not in dict_reader.fieldnames
            or "company_url" not in dict_reader.fieldnames
        ):
            st.error("CSV must contain 'company_name' and 'company_url' columns.")
            st.stop()

        rows = list(dict_reader)
        if not rows:
            st.warning("Uploaded CSV contains no rows.")
            st.stop()

        progress = st.progress(0, text="Starting batch...")
        batch_results: list[dict] = []
        for i, row in enumerate(rows):
            name = (row.get("company_name") or "").strip()
            url = (row.get("company_url") or "").strip()
            row_tone = (row.get("tone") or "").strip().lower() or batch_tone
            progress.progress(i / max(len(rows), 1), text=f"Processing {name or '(missing)'}...")

            if not name or not url:
                batch_results.append({
                    "company_name": name or "(missing)",
                    "company_url": url or "(missing)",
                    "status": "failed",
                    "tone": row_tone,
                    "error": "Missing company_name or company_url",
                })
                continue

            try:
                normalized_url = normalize_company_url(url)
                r = generate_cold_email(
                    name,
                    normalized_url,
                    tone=row_tone,
                    target_industry=batch_target_industry or None,
                )
                batch_results.append({
                    "company_name": name,
                    "company_url": normalized_url,
                    "status": "success",
                    "tone": r.tone,
                    "lead_score": r.lead_score.score,
                    "score_explanation": r.lead_score.explanation,
                    "subject_line": r.subject_line,
                    "email_body": r.email_body,
                    "selected_hook": r.selected_hook,
                    "selected_hook_source_url": r.selected_hook_source_url or "",
                    "sources_used": r.sources_used,
                    "review_status": r.review_status,
                    "processing_time_seconds": r.processing_time_seconds,
                    "error": "",
                })
            except AlreadyProcessedError as e:
                batch_results.append({
                    "company_name": name,
                    "company_url": url,
                    "status": "skipped_duplicate",
                    "tone": row_tone,
                    "lead_score": e.existing.get("lead_score", ""),
                    "subject_line": e.existing.get("subject_line", ""),
                    "email_body": e.existing.get("email_body", ""),
                    "error": "Already processed",
                })
            except RateLimitExceeded as e:
                batch_results.append({
                    "company_name": name,
                    "company_url": url,
                    "status": "rate_limited",
                    "tone": row_tone,
                    "error": str(e),
                })
                time.sleep(5)
            except Exception as e:
                batch_results.append({
                    "company_name": name,
                    "company_url": url,
                    "status": "failed",
                    "tone": row_tone,
                    "error": str(e),
                })

        progress.progress(1.0, text="Done")
        st.session_state["last_batch_results"] = batch_results

    if st.session_state.get("last_batch_results"):
        saved_batch = st.session_state["last_batch_results"]
        succeeded = sum(1 for r in saved_batch if r["status"] == "success")
        skipped = sum(1 for r in saved_batch if r["status"] == "skipped_duplicate")
        failed = sum(1 for r in saved_batch if r["status"] in ("failed", "rate_limited"))

        s1, s2, s3 = st.columns(3)
        s1.metric("Succeeded", succeeded)
        s2.metric("Skipped Duplicates", skipped)
        s3.metric("Failed / Rate Limited", failed)

        st.dataframe(saved_batch, use_container_width=True, hide_index=True)

        st.download_button(
            label="⬇️ Download Batch Results as CSV",
            data=_results_to_csv_bytes(saved_batch),
            file_name="b2b_sales_batch_emails.csv",
            mime="text/csv",
        )

# -------------------------------------------------------- Lead & Email History ---
with tab_history:
    history = list_lead_history(limit=200)
    if not history:
        st.write("No companies or generated emails saved yet.")
    else:
        top_left, top_right = st.columns([3, 1])
        with top_left:
            filter_text = st.text_input("Filter history by company name", placeholder="Type company name...")
        with top_right:
            st.write("")
            st.download_button(
                label="⬇️ Export All as CSV",
                data=_results_to_csv_bytes(history),
                file_name="b2b_sales_history.csv",
                mime="text/csv",
            )

        filtered = (
            [h for h in history if filter_text.strip().lower() in h["company_name"].lower()]
            if filter_text.strip()
            else history
        )

        summary_rows = [
            {
                "ID": h["id"],
                "Company": h["company_name"],
                "URL": h["company_url"],
                "Tone": h["tone"].title(),
                "Lead Score": f"{h['lead_score']} ({h['score_tier']})",
                "Subject": h["subject_line"],
                "Review": h["review_status"],
                "Created": h["created_at"],
            }
            for h in filtered
        ]
        st.dataframe(summary_rows, use_container_width=True, hide_index=True)

        if filtered:
            st.subheader("Inspect or Delete Saved Email")
            record_options = {
                f"#{h['id']} — {h['company_name']} ({h['tone'].title()}, Score {h['lead_score']}/100)": h
                for h in filtered
            }
            chosen_label = st.selectbox("Select a saved email record", list(record_options.keys()))
            chosen = record_options[chosen_label]

            c_left, c_right = st.columns([4, 1])
            with c_left:
                st.markdown(f"**Subject:** {chosen['subject_line']}")
                st.text_area(
                    "Generated Email Body",
                    value=chosen["email_body"],
                    height=130,
                    disabled=True,
                    key=f"hist_body_{chosen['id']}",
                )
                st.caption(f"Lead Score: {chosen['score_explanation']}")
                if chosen.get("selected_hook"):
                    hook_link = (
                        f" ([Source]({chosen['selected_hook_source_url']}))"
                        if chosen.get("selected_hook_source_url")
                        else ""
                    )
                    st.markdown(f"**Selected Hook:** {chosen['selected_hook']}{hook_link}")
                if chosen.get("sources_used"):
                    with st.expander("Sources used"):
                        for u in chosen["sources_used"]:
                            st.markdown(f"- [{u}]({u})")

            with c_right:
                if st.button("🗑️ Delete This Record", key=f"del_rec_{chosen['id']}"):
                    if delete_email_record(chosen["id"]):
                        st.success(f"Deleted record #{chosen['id']}")
                        st.rerun()
                if st.button("🗑️ Delete All for Company", key=f"del_comp_{chosen['id']}"):
                    if remove_from_log(chosen["company_name"]):
                        st.success(f"Deleted all records for {chosen['company_name']}")
                        st.rerun()
