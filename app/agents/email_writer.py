"""
Email Writer Agent: drafts concise, tone-tailored cold emails grounded in verified research.
"""
from app.llm_client import call_llm_json
from app.schemas import DraftEmail, EmailTone, Hook, ResearchData, normalize_tone

TONE_GUIDELINES: dict[str, str] = {
    "professional": (
        "Professional: crisp, executive, polished, respectful, and concise without buzzwords."
    ),
    "friendly": (
        "Friendly: warm, conversational, approachable, peer-to-peer, and human while staying brief."
    ),
    "persuasive": (
        "Persuasive: outcome-oriented, emphasizing measurable ROI and clear cost of inaction "
        "without hype or exaggerated claims."
    ),
}

SYSTEM_PROMPT = """You are a B2B outbound copywriter focused on concise, high-reply cold emails.

Write a 3-4 sentence cold email using the provided company research, selected hook,
and requested tone.

Structure:
1. Opening (1 sentence): reference the verified hook naturally.
2. Value proposition (1-2 sentences): connect a concrete benefit to their role or industry challenge.
3. Call to action (1 sentence): low-friction next step (e.g., quick 5-minute chat or sharing a brief example).

Constraints:
- Under 80 words total and at most 4 sentences.
- Subject line at most 5 words.
- Focus on "you"/"your" far more than "I"/"we"/"our".
- Mention no attachments.
- Cite ONLY facts present in the provided research or hook; never fabricate metrics or claims.

Return ONLY a raw JSON object:
{"subject_line": "", "email_body": ""}
"""


def run_email_writer(
    research_data: ResearchData,
    selected_hook: Hook,
    tone: EmailTone = "professional",
) -> DraftEmail:
    """Generate a draft cold email in the specified tone."""
    resolved_tone = normalize_tone(tone)
    user_prompt = (
        f"Requested Tone: {resolved_tone}\n"
        f"Tone Guidance: {TONE_GUIDELINES[resolved_tone]}\n\n"
        f"Company Research Data:\n{research_data.model_dump_json(indent=2)}\n\n"
        f"Selected Hook:\n{selected_hook.model_dump_json(indent=2)}\n\n"
        "Return the JSON object with subject_line and email_body."
    )
    result = call_llm_json(SYSTEM_PROMPT, user_prompt)
    return DraftEmail(**result)
