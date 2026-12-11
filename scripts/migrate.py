"""Idempotent SQL migration runner for LedgerScale."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import psycopg

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

ROOT_DIR = Path(__file__).resolve().parent.parent
SQL_DIR = ROOT_DIR / "sql"


def get_database_url() -> str:
    return os.environ.get(
        "DATABASE_URL",
        "postgresql://ledgerscale:ledgerscale@localhost:5432/ledgerscale",
    )


def run_migrations(database_url: str | None = None) -> list[str]:
    """Apply all pending SQL files in sql/ in lexical order inside transactions."""
    dsn = database_url or get_database_url()
    sql_files = sorted(SQL_DIR.glob("*.sql"))
    applied_now: list[str] = []

    with psycopg.connect(dsn, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    filename TEXT PRIMARY KEY,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
                """
            )
            conn.commit()

            cur.execute("SELECT filename FROM schema_migrations;")
            already_applied = {row[0] for row in cur.fetchall()}

        for sql_file in sql_files:
            if sql_file.name in already_applied:
                logger.info("Skipping already applied migration: %s", sql_file.name)
                continue

            logger.info("Applying migration: %s", sql_file.name)
            sql_content = sql_file.read_text(encoding="utf-8")
            with conn.cursor() as cur:
                cur.execute(sql_content)
                cur.execute(
                    "INSERT INTO schema_migrations (filename) VALUES (%s);",
                    (sql_file.name,),
                )
            conn.commit()
            applied_now.append(sql_file.name)
            logger.info("Applied migration: %s", sql_file.name)

    return applied_now


if __name__ == "__main__":
    applied = run_migrations()
    if applied:
        logger.info("Successfully applied %d migration(s): %s", len(applied), applied)
    else:
        logger.info("Database schema is already up to date.")
