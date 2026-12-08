"""
Email Reviewer Agent: evaluates drafts against quality, tone, and factual grounding checks.
"""
from app.llm_client import call_llm_json
from app.schemas import DraftEmail, EmailTone, ResearchData, ReviewResult, normalize_tone

SYSTEM_PROMPT = """You are a strict outbound email reviewer responsible for quality, tone, and accuracy.

Inspect the draft against all six criteria. If any criterion fails, rewrite the email immediately
using only verified facts from the research data while preserving the requested tone.

Criteria:
1. Personalization: must reference a concrete company fact beyond just the company name.
2. Brevity: must stay under 80 words with zero filler.
3. Recipient focus: "you"/"your" must substantially outnumber "I"/"we"/"our".
4. Clear value: benefit must be concrete, not vague buzzwords.
5. Low-friction CTA: must propose a specific, easy next step.
6. Grounding & tone: zero unsupported claims beyond Original Research Data, and must match Requested Tone.

Return ONLY a raw JSON object:
{
  "review_result": "PASS" or "FAIL",
  "feedback": ["issue 1", "issue 2"],
  "final_email": {"subject_line": "", "email_body": ""}
}

When all criteria pass, set "review_result" to "PASS", "feedback" to [], and keep the email unchanged.
"""


def run_email_reviewer(
    research_data: ResearchData,
    draft_email: DraftEmail,
    tone: EmailTone = "professional",
) -> ReviewResult:
    """Evaluate a drafted email and rewrite it if any quality check fails."""
    resolved_tone = normalize_tone(tone)
    user_prompt = (
        f"Requested Tone: {resolved_tone}\n\n"
        f"Original Research Data:\n{research_data.model_dump_json(indent=2)}\n\n"
        f"Drafted Email:\n{draft_email.model_dump_json(indent=2)}\n\n"
        "Return the review_result, feedback, and final_email as JSON."
    )
    result = call_llm_json(SYSTEM_PROMPT, user_prompt)
    return ReviewResult(**result)
