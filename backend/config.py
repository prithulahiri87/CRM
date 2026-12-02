"""Connection settings from the environment. No passwords are stored here."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
PORTAL_ROOT = Path.home() / "Desktop" / "rag-chatbot"
PORTAL_ENV = PORTAL_ROOT / ".env"

load_dotenv(ROOT / ".env")
load_dotenv(PORTAL_ENV, override=False)


def postgres_settings() -> dict:
    port = os.getenv("POSTGRES_PORT", "5432").strip() or "5432"
    settings = {
        "host": os.getenv("POSTGRES_HOST", "127.0.0.1").strip() or "127.0.0.1",
        "port": int(port),
        "dbname": os.getenv("POSTGRES_DB", "").strip(),
        "user": os.getenv("POSTGRES_USER", "").strip(),
    }
    password = os.getenv("POSTGRES_PASSWORD", "").strip()
    if password:
        settings["password"] = password
    return settings


def qdrant_url() -> str:
    return os.getenv("QDRANT_URL", "").strip()


def qdrant_api_key() -> str:
    return os.getenv("QDRANT_API_KEY", "").strip()


def qdrant_path() -> Path:
    configured = os.getenv("QDRANT_PATH", "").strip()
    if configured:
        return Path(configured).expanduser()
    return ROOT / "data" / "qdrant"


def chroma_path() -> Path | None:
    configured = os.getenv("CHROMA_PATH", "").strip()
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_dir() else None
    sibling = PORTAL_ROOT / "backend" / "chroma_data"
    return sibling if sibling.is_dir() else None
