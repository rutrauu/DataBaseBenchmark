"""Idempotent Redis Streams consumer with retry tracking and Dead Letter Queue (DLQ)."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from app.db import Database
from app.redis_client import RedisService
from app.workers.outbox_relay import EVENTS_STREAM

logger = logging.getLogger(__name__)

DLQ_STREAM = "ledger:events:dlq"
CONSUMER_GROUP = "ledger_workers"

EventHandler = Callable[[str, dict[str, Any]], None]


def default_event_handler(event_type: str, payload: dict[str, Any]) -> None:
    """Default downstream handler simulating webhook dispatch & fraud scoring."""
    metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    if payload.get("simulate_failure") or metadata.get("simulate_failure"):
        raise RuntimeError("Simulated downstream webhook/fraud-check failure")
    logger.debug("Handled event_type=%s payload_keys=%s", event_type, list(payload.keys()))


def process_batch(
    db: Database,
    redis_svc: RedisService,
    consumer_name: str,
    stream_name: str = EVENTS_STREAM,
    dlq_stream: str = DLQ_STREAM,
    group_name: str = CONSUMER_GROUP,
    count: int = 20,
    block_ms: int = 1000,
    handler: EventHandler | None = None,
    max_retries: int = 3,
) -> dict[str, int]:
    """Consume a batch from Redis Streams with consumer idempotency and DLQ routing."""
    event_handler = handler or default_event_handler
    redis_svc.ensure_consumer_group(stream_name, group_name)
    # Reclaim/retry pending messages for this consumer before fetching new '>' entries
    messages = redis_svc.xreadgroup(
        group=group_name,
        consumer=consumer_name,
        stream=stream_name,
        count=count,
        block_ms=0,
        stream_id="0",
    )
    has_pending = any(entries for _s, entries in messages)
    if not has_pending:
        messages = redis_svc.xreadgroup(
            group=group_name,
            consumer=consumer_name,
            stream=stream_name,
            count=count,
            block_ms=block_ms,
            stream_id=">",
        )

    stats = {"processed": 0, "deduplicated": 0, "retried": 0, "dlq": 0}
    retry_hash_key = f"{stream_name}:retries"

    for _stream, entries in messages:
        for message_id, fields in entries:
            event_id = str(fields.get("event_id") or message_id)
            event_type = str(fields.get("event_type") or "UNKNOWN")
            raw_payload = fields.get("payload", "{}")
            try:
                payload = (
                    json.loads(raw_payload)
                    if isinstance(raw_payload, str)
                    else dict(raw_payload)
                )
            except json.JSONDecodeError:
                payload = {"raw": raw_payload}

            try:
                already_processed = False
                with db.transaction() as conn:
                    inserted = conn.execute(
                        """
                        INSERT INTO processed_events (event_id, event_type)
                        VALUES (%s, %s)
                        ON CONFLICT (event_id) DO NOTHING
                        RETURNING event_id
                        """,
                        (event_id, event_type),
                    ).fetchone()

                    if inserted is None:
                        already_processed = True
                    else:
                        event_handler(event_type, payload)

                redis_svc.xack(stream_name, group_name, message_id)
                redis_svc.client.hdel(retry_hash_key, event_id)

                if already_processed:
                    stats["deduplicated"] += 1
                else:
                    stats["processed"] += 1

            except Exception as exc:  # noqa: BLE001
                retries = int(redis_svc.client.hincrby(retry_hash_key, event_id, 1))
                logger.warning(
                    "Error processing event_id=%s (attempt %d/%d): %s",
                    event_id,
                    retries,
                    max_retries,
                    exc,
                )
                if retries >= max_retries:
                    redis_svc.xadd(
                        dlq_stream,
                        {
                            "event_id": event_id,
                            "event_type": event_type,
                            "original_stream": stream_name,
                            "original_message_id": str(message_id),
                            "payload": json.dumps(payload, default=str),
                            "error": str(exc),
                            "retries": str(retries),
                        },
                    )
                    redis_svc.xack(stream_name, group_name, message_id)
                    redis_svc.client.hdel(retry_hash_key, event_id)
                    stats["dlq"] += 1
                else:
                    stats["retried"] += 1

    return stats
