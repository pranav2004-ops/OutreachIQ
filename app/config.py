"""
Application configuration loaded from environment variables (.env).
"""
import os
from dotenv import load_dotenv

load_dotenv()


class Settings:
    """Runtime settings backed by environment variables."""

    GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "")
    GROQ_MODEL: str = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    TAVILY_API_KEY: str = os.getenv("TAVILY_API_KEY", "")

    RATE_LIMIT_PER_MINUTE: int = int(os.getenv("RATE_LIMIT_PER_MINUTE", "10"))
    MAX_REVIEW_ATTEMPTS: int = int(os.getenv("MAX_REVIEW_ATTEMPTS", "3"))
    SENT_LOG_DB_PATH: str = os.getenv("SENT_LOG_DB_PATH", "sent_log.db")


settings = Settings()


def validate_settings() -> list[str]:
    """Return human-readable configuration errors, or an empty list if valid."""
    issues: list[str] = []
    if not settings.GROQ_API_KEY.strip():
        issues.append(
            "GROQ_API_KEY is missing. Create one at https://console.groq.com/keys and add it to .env."
        )
    if not settings.TAVILY_API_KEY.strip():
        issues.append(
            "TAVILY_API_KEY is missing. Create one at https://app.tavily.com and add it to .env."
        )
    return issues
