"""
Prompt 3: Email Writer Agent
"""
from app.llm_client import call_llm_json
from app.schemas import ResearchData, Hook, DraftEmail, EmailTone, normalize_tone

TONE_GUIDELINES: dict[str, str] = {
    "professional": (
        "Professional: crisp, polished, executive-ready, respectful, and concise without buzzwords."
    ),
    "friendly": (
        "Friendly: warm, conversational, approachable, peer-to-peer, and human while staying brief."
    ),
    "persuasive": (
        "Persuasive: outcome-oriented, highlights clear cost of inaction and measurable business "
        "value, confident and compelling without hype or exaggeration."
    ),
}

SYSTEM_PROMPT = """You are a senior B2B sales copywriter who specializes in cold email outreach
that gets high reply rates.

Your Task:
Write a highly personalized, 3-4 sentence cold email using the provided company research,
the selected hook, and the requested tone.

Email Structure:
1. Opening (1 sentence): use the hook to show you've done your research
2. Value Proposition (1-2 sentences): how you solve a specific problem for THEIR industry/role
3. Call to Action (1 sentence): a low-friction next step

Strict Rules:
- Maximum 4 sentences, under 80 words total
- No fluff — cut every unnecessary word
- Name their company or their specific situation
- Use "you"/"your" more than "I"/"we"/"our"
- One clear, low-friction CTA (e.g. "Mind if I send over a quick case study?", "Open to a 5-min chat next week?")
- No attachments mentioned
- Only reference facts, news, tech stack, or people explicitly present in the provided research/hook; never invent unsupported claims

Output ONLY a raw JSON object:
{"subject_line": "", "email_body": ""}

Subject line max 5 words.
"""


def run_email_writer(
    research_data: ResearchData,
    selected_hook: Hook,
    tone: EmailTone = "professional",
) -> DraftEmail:
    resolved_tone = normalize_tone(tone)
    tone_instruction = TONE_GUIDELINES[resolved_tone]
    user_prompt = (
        f"Requested Tone: {resolved_tone}\n"
        f"Tone Guidance: {tone_instruction}\n\n"
        f"Company Research Data:\n{research_data.model_dump_json(indent=2)}\n\n"
        f"Selected Hook:\n{selected_hook.model_dump_json(indent=2)}\n\n"
        "Provide the JSON object with subject_line and email_body."
    )
    result = call_llm_json(SYSTEM_PROMPT, user_prompt)
    return DraftEmail(**result)
