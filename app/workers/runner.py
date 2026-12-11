"""CLI worker loop running the Outbox Relay and Redis Streams Consumer."""

from __future__ import annotations

import logging
import os
import signal
import socket
import time

from app.config import get_settings
from app.db import Database
from app.redis_client import RedisService
from app.workers.outbox_relay import relay_pending_events
from app.workers.stream_consumer import process_batch

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def main() -> None:
    settings = get_settings()
    db = Database(settings.database_url, min_size=1, max_size=5)
    redis_svc = RedisService(settings.redis_url)
    consumer_name = f"{socket.gethostname()}-{os.getpid()}"
    running = True

    def _stop(_signum: int, _frame) -> None:
        nonlocal running
        logger.info("Shutdown signal received; draining worker loop...")
        running = False

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    logger.info("LedgerScale worker started (consumer=%s)", consumer_name)
    try:
        while running:
            relayed = relay_pending_events(db, redis_svc, batch_size=50)
            stats = process_batch(
                db=db,
                redis_svc=redis_svc,
                consumer_name=consumer_name,
                count=20,
                block_ms=500,
            )
            if relayed == 0 and sum(stats.values()) == 0:
                time.sleep(0.25)
    finally:
        db.close()
        redis_svc.close()
        logger.info("LedgerScale worker stopped cleanly.")


if __name__ == "__main__":
    main()
