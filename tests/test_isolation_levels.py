"""Integration tests proving PostgreSQL isolation level behavior."""

from __future__ import annotations

import pytest

from benchmarks.isolation_lab import run_lost_update_experiment, run_write_skew_experiment

pytestmark = pytest.mark.integration


def test_for_update_prevents_lost_updates(migrated_db: str) -> None:
    result = run_lost_update_experiment(migrated_db)
    assert result["locked_final"] == result["expected"]


def test_serializable_prevents_write_skew_with_40001(migrated_db: str) -> None:
    result = run_write_skew_experiment(migrated_db)
    assert result["serialization_failures"] == 1
    assert result["serializable_sum"] >= 5_000
