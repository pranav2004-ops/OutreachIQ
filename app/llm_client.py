"""
Groq LLM client helper for structured JSON responses.
"""
import json
import re
from groq import Groq

from app.config import settings

_groq_client: Groq | None = None


def _get_client() -> Groq:
    global _groq_client
    if _groq_client is None:
        if not settings.GROQ_API_KEY.strip():
            raise RuntimeError(
                "GROQ_API_KEY is not configured. Add it to your .env file "
                "(https://console.groq.com/keys)."
            )
        _groq_client = Groq(api_key=settings.GROQ_API_KEY)
    return _groq_client


def _strip_json_fences(text: str) -> str:
    """Extract raw JSON from markdown fences or surrounding explanatory text."""
    cleaned = re.sub(
        r"^```(?:json)?\s*|\s*```$",
        "",
        (text or "").strip(),
        flags=re.MULTILINE,
    ).strip()

    if cleaned.startswith("{") or cleaned.startswith("["):
        return cleaned

    decoder = json.JSONDecoder()
    for index, char in enumerate(cleaned):
        if char in ("{", "["):
            try:
                _, end_offset = decoder.raw_decode(cleaned[index:])
                return cleaned[index : index + end_offset]
            except json.JSONDecodeError:
                continue
    return cleaned


def call_llm_json(system_prompt: str, user_prompt: str, max_retries: int = 2) -> dict | list:
    """Invoke Groq chat completions and parse the output into JSON with retries."""
    client = _get_client()
    last_error: Exception | None = None

    for attempt in range(max_retries + 1):
        prompt = system_prompt
        if attempt > 0:
            prompt += (
                "\n\nIMPORTANT: Return strictly valid raw JSON only. "
                "Do not wrap the JSON in markdown fences or include extra prose."
            )

        completion = client.chat.completions.create(
            model=settings.GROQ_MODEL,
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.4,
            max_tokens=2000,
        )
        content = completion.choices[0].message.content or ""
        extracted = _strip_json_fences(content)

        try:
            return json.loads(extracted)
        except json.JSONDecodeError as exc:
            last_error = exc

    raise ValueError(
        f"Model response was not valid JSON after {max_retries + 1} attempts: {last_error}"
    )
