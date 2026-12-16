"""Centralized runtime configuration for SignalDesk.

Every knob is environment-driven so the same image can run unmodified in
development, CI, and production. Values are read from the process environment
and, when present, from `.env.local` or `.env` at the repository root. See
`.env.example` for a documented template.
"""

import os
from pathlib import Path

# Load environment files once, without overriding variables that CI/deployments set
# explicitly (load_dotenv is a no-op when python-dotenv isn't installed).
# `.env.local` is loaded first because the Neon CLI writes branch env vars there.
try:  # pragma: no cover - trivial import guard
    from dotenv import load_dotenv

    if not os.getenv("SIGNALDESK_DISABLE_DOTENV"):
        _root = Path(__file__).resolve().parent.parent.parent
        for _name in (".env.local", ".env"):
            _path = _root / _name
            if _path.exists():
                load_dotenv(_path, override=False)
except Exception:  # noqa: BLE001
    pass


def _bool(name: str, default: str = "false") -> bool:
    """Read a boolean environment variable."""
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    """Read an integer environment variable, falling back to the default when unset or invalid."""
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    """Read a float environment variable, falling back to the default when unset or invalid."""
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def _csv(name: str, default: str = "") -> list[str]:
    """Read a comma-separated environment variable as a list of trimmed values."""
    return [v.strip() for v in os.getenv(name, default).split(",") if v.strip()]


APP_ENV = os.getenv("APP_ENV", "development").strip().lower()  # development | production
VERSION = "2.3.0"

# Comma-separated list. "*" opens the API to any origin (fine for local dev;
# set explicit origins in production, e.g. "https://dash.example.com").
CORS_ORIGINS = _csv("CORS_ORIGINS", "*")

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").strip().upper()

INGEST_INTERVAL_MINUTES = _int("INGEST_INTERVAL_MINUTES", 15)
INGEST_COOLDOWN_SECONDS = _int("INGEST_COOLDOWN_SECONDS", 20)  # min seconds between manual ingests
FEED_TIMEOUT_SECONDS = _float("FEED_TIMEOUT_SECONDS", 5.0)  # timeout per feed request
INGEST_WORKERS = _int("INGEST_WORKERS", 15)  # feeds fetched in parallel
INGEST_MAX_SECONDS = _float("INGEST_MAX_SECONDS", 12.0)  # hard budget for fetching all feeds
ENRICH_BATCH_SIZE = _int("ENRICH_BATCH_SIZE", 30)  # articles enriched with full text per background pass
ENRICH_MAX_SECONDS = _float("ENRICH_MAX_SECONDS", 25.0)  # hard budget for one background enrichment run

# Only ingest stories published within this many days (0 disables the filter).
MAX_ARTICLE_AGE_DAYS = _int("MAX_ARTICLE_AGE_DAYS", 7)

SCHEDULER_DISABLED = _bool("SCHEDULER_DISABLED")

# --------------------------------------------------------------------------- #
# Optional LLM analysis (any OpenAI-compatible endpoint: OpenAI, Ollama,
# LM Studio, vLLM, OpenRouter, …). Off by default: the deterministic analyzer
# always works, and the LLM simply upgrades summaries when configured.
# --------------------------------------------------------------------------- #

LLM_ENABLED = _bool("LLM_ENABLED")
LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini").strip()
LLM_TIMEOUT = _int("LLM_TIMEOUT", 45)  # seconds per model request
LLM_MAX_INPUT_CHARS = _int("LLM_MAX_INPUT_CHARS", 12000)  # article text is truncated to this before prompting

# --------------------------------------------------------------------------- #
# Digest delivery (Slack incoming webhook and/or SMTP email)
# --------------------------------------------------------------------------- #

SLACK_WEBHOOK_URL = os.getenv("SLACK_WEBHOOK_URL", "").strip()
DIGEST_EMAILS = _csv("DIGEST_EMAILS")
SMTP_HOST = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT = _int("SMTP_PORT", 587)
SMTP_USER = os.getenv("SMTP_USER", "").strip()
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "").strip()
SMTP_FROM = os.getenv("SMTP_FROM", SMTP_USER).strip()
SMTP_TLS = _bool("SMTP_TLS", "true")

# UTC hour (0-23) at which the daily brief is delivered automatically.
# -1 disables scheduled delivery. Manual delivery is always available from
# the dashboard / POST /api/digest/send.
DIGEST_HOUR = _int("DIGEST_HOUR", -1)

# --------------------------------------------------------------------------- #
# Optional API-key protection for mutating endpoints. When set, POST/DELETE
# requests must send `X-API-Key: <token>` (or `Authorization: Bearer <token>`).
# --------------------------------------------------------------------------- #

API_TOKEN = os.getenv("API_TOKEN", "").strip()

# Shared secret that Vercel Cron sends as a Bearer token to /api/cron/ingest.
CRON_SECRET = os.getenv("CRON_SECRET", "").strip()

# Demo mode: visitors can request a short-lived token that only allows running an ingest.
DEMO_MODE = _bool("DEMO_MODE")
DEMO_TTL_SECONDS = _int("DEMO_TTL_SECONDS", 2 * 60 * 60)

# --------------------------------------------------------------------------- #
# Private workspaces: each visitor gets their own feeds and watchlist, isolated from everyone else.
# Tokens are signed with SESSION_SECRET (defaults to API_TOKEN); without either, workspaces are off.
# --------------------------------------------------------------------------- #

SESSION_SECRET = os.getenv("SESSION_SECRET", "").strip() or API_TOKEN
WORKSPACE_TTL_DAYS = _int("WORKSPACE_TTL_DAYS", 7)  # a workspace's data is deleted after this
WORKSPACE_MAX_FEEDS = _int("WORKSPACE_MAX_FEEDS", 8)
WORKSPACE_MAX_WATCHES = _int("WORKSPACE_MAX_WATCHES", 10)
WORKSPACE_MAX_ARTICLES = _int("WORKSPACE_MAX_ARTICLES", 600)
WORKSPACE_CREATES_PER_HOUR = _int("WORKSPACE_CREATES_PER_HOUR", 20)  # per client IP

# --------------------------------------------------------------------------- #
# Private user accounts and Google OAuth.
# Sign-in tokens are signed with AUTH_SECRET (falling back to SESSION_SECRET, API_TOKEN or a local default).
# Google OAuth is enabled when GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are set.
# --------------------------------------------------------------------------- #

AUTH_SECRET = os.getenv("AUTH_SECRET", "").strip()
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
GOOGLE_REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI", "").strip()
APP_URL = os.getenv("APP_URL", "").strip().rstrip("/")
ACCOUNT_TTL_DAYS = _int("ACCOUNT_TTL_DAYS", 30)

# --------------------------------------------------------------------------- #
# Optional semantic embeddings for story clustering (any OpenAI-compatible /embeddings endpoint).
# Off by default: without it clustering stays lexical. Base URL and key default to the LLM_* ones.
# --------------------------------------------------------------------------- #

EMBEDDINGS_ENABLED = _bool("EMBEDDINGS_ENABLED")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small").strip()
EMBEDDING_BASE_URL = (os.getenv("EMBEDDING_BASE_URL", "").strip() or LLM_BASE_URL).rstrip("/")
EMBEDDING_API_KEY = os.getenv("EMBEDDING_API_KEY", "").strip() or LLM_API_KEY
EMBEDDING_DIMENSIONS = _int("EMBEDDING_DIMENSIONS", 256)  # 0 keeps the model's full size
EMBED_SIM_MIN = _float("EMBED_SIM_MIN", 0.78)  # cosine at or above which two headlines are the same event
