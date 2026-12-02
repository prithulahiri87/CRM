"""PostgreSQL access for the admin console."""

from __future__ import annotations

import psycopg
from psycopg.rows import dict_row

from backend.config import postgres_settings


def connect():
    settings = postgres_settings()
    if not settings["dbname"] or not settings["user"]:
        raise RuntimeError("Set POSTGRES_DB and POSTGRES_USER before starting the admin console.")
    conn = psycopg.connect(**settings, row_factory=dict_row)
    conn.execute("SET search_path TO spl_portal, public")
    return conn
