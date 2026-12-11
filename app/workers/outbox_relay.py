"""Transactional Outbox relay using PostgreSQL FOR UPDATE SKIP LOCKED."""

from __future__ import annotations

import json
import logging

from app.db import Database
from app.redis_client import RedisService

logger = logging.getLogger(__name__)

EVENTS_STREAM = "ledger:events"


def relay_pending_events(
    db: Database,
    redis_svc: RedisService,
    batch_size: int = 50,
    stream_name: str = EVENTS_STREAM,
) -> int:
    """Poll pending outbox events with SKIP LOCKED, publish to Redis Streams, and mark PUBLISHED."""
    published_ids: list[int] = []

    with db.transaction() as conn:
        rows = conn.execute(
            """
            SELECT id, aggregate_type, aggregate_id, event_type, payload, created_at
            FROM outbox_events
            WHERE status = 'PENDING'
            ORDER BY id
            FOR UPDATE SKIP LOCKED
            LIMIT %s
            """,
            (batch_size,),
        ).fetchall()

        if not rows:
            return 0

        for row in rows:
            event_id = f"outbox:{row['id']}"
            redis_svc.xadd(
                stream_name,
                {
                    "event_id": event_id,
                    "outbox_id": str(row["id"]),
                    "aggregate_type": str(row["aggregate_type"]),
                    "aggregate_id": str(row["aggregate_id"]),
                    "event_type": str(row["event_type"]),
                    "payload": json.dumps(row["payload"], default=str),
                    "created_at": row["created_at"].isoformat(),
                },
            )
            published_ids.append(int(row["id"]))

        conn.execute(
            """
            UPDATE outbox_events
            SET status = 'PUBLISHED', published_at = NOW()
            WHERE id = ANY(%s)
            """,
            (published_ids,),
        )

    logger.info("Relayed %d outbox event(s) to Redis stream '%s'", len(published_ids), stream_name)
    return len(published_ids)
