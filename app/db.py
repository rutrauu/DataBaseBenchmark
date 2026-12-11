"""PostgreSQL connection pool and ACID transaction helpers using psycopg3."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

VALID_ISOLATION_LEVELS = frozenset({"READ COMMITTED", "REPEATABLE READ", "SERIALIZABLE"})


class Database:
    """Thread-safe PostgreSQL connection pool wrapper."""

    def __init__(self, dsn: str, min_size: int = 2, max_size: int = 20) -> None:
        self._dsn = dsn
        self._pool = ConnectionPool(
            conninfo=dsn,
            min_size=min_size,
            max_size=max_size,
            kwargs={"row_factory": dict_row},
            open=True,
        )

    def close(self) -> None:
        self._pool.close()

    @contextmanager
    def connection(self) -> Iterator[psycopg.Connection]:
        with self._pool.connection() as conn:
            yield conn

    @contextmanager
    def transaction(self, isolation_level: str | None = None) -> Iterator[psycopg.Connection]:
        """Yield a connection inside an explicit transaction block."""
        if isolation_level is not None and isolation_level.upper() not in VALID_ISOLATION_LEVELS:
            raise ValueError(f"Unsupported isolation level: {isolation_level}")

        with self._pool.connection() as conn:
            with conn.transaction():
                if isolation_level is not None:
                    conn.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation_level.upper()}")
                yield conn

    def ping(self) -> float:
        """Execute a lightweight query and return roundtrip latency in milliseconds."""
        start = time.perf_counter()
        with self._pool.connection() as conn:
            conn.execute("SELECT 1")
        return round((time.perf_counter() - start) * 1000.0, 2)
