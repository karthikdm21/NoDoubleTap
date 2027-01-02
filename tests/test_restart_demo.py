"""Real Windows-compatible subprocess exits against owned synthetic SQLite files."""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from agent_transaction_lab import restart_store
from agent_transaction_lab.oracle import evaluate_ledger
from agent_transaction_lab.service import ServiceError

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("fault", "initial_status", "initial_count", "attempts"),
    [
        ("before-commit", "not_found", 0, 2),
        ("after-commit", "committed", 1, 1),
    ],
)
def test_cli_recovers_across_worker_exit(tmp_path, fault, initial_status, initial_count, attempts):
    result = subprocess.run(
        [sys.executable, "-m", "agent_transaction_lab.restart_demo", "--fault", fault],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert result.returncode == 0, result.stderr
    assert not result.stderr
    report = json.loads(result.stdout)
    assert report["scenario_id"] == f"restart_{fault.replace('-', '_')}_v1"
    assert report["initial_worker_exit"] == 23
    assert report["initial_ledger_effect_count"] == initial_count
    assert report["initial_refunded_minor"] == initial_count * 2500
    assert report["initial_ledger_assertions_passed"]
    assert report["initial_status"] == initial_status
    assert report["refund_attempts"] == attempts and report["status_queries"] == 1
    assert report["outcome"] == "committed" and report["recovery_policy_passed"]
    assert report["ledger_assertions_passed"]
    assert (report["ledger_effect_count"], report["refunded_minor"]) == (1, 2500)
    assert report["remaining_minor"] == 7500
    assert not list(tmp_path.iterdir())
    assert "approval_demo_001" not in result.stdout


def test_reopen_replays_only_the_original_persisted_key_and_payload(tmp_path):
    path = tmp_path / "fake.sqlite3"
    restart_store.create_fixture(path)
    key, request = restart_store.original_intent(path)
    original = restart_store.apply_refund(path, key, request)
    assert original == restart_store.lookup(path, key)
    assert original == restart_store.apply_refund(path, key, request)
    for changed_key, changed_payload in (
        ("new_key", request),
        (key, request.model_copy(update={"amount_minor": 3500})),
    ):
        with pytest.raises(ServiceError):
            restart_store.apply_refund(path, changed_key, changed_payload)
    ledger, approvals, operations = restart_store.inspect(path)
    assert evaluate_ledger(ledger, approvals, operations).consistent
    assert ledger.effects == (original.effect,)
    assert ledger.refunded_minor == 2500


def test_missing_or_unrelated_store_is_never_created_reset_or_written(tmp_path):
    path = tmp_path / "fake.sqlite3"
    with pytest.raises(sqlite3.OperationalError):
        restart_store.original_intent(path)
    assert not path.exists()
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE unrelated (value TEXT)")
        db.execute("INSERT INTO unrelated VALUES ('keep')")
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        restart_store.create_fixture(path)
    with pytest.raises(ValueError, match="Not a version-1"):
        restart_store.apply_refund(path, restart_store.KEY, restart_store.FIXTURE)
    assert before == path.read_bytes()


def test_corrupt_receipt_is_not_a_confirmed_replay(tmp_path):
    path = tmp_path / "fake.sqlite3"
    restart_store.create_fixture(path)
    key, request = restart_store.original_intent(path)
    restart_store.apply_refund(path, key, request)
    # Deliberately corrupt the owned fixture to establish the validation boundary.
    with sqlite3.connect(path) as db:
        db.execute("UPDATE operations SET payload_hash = 'invalid'")
    with pytest.raises(ValueError, match="does not match"):
        restart_store.apply_refund(path, key, request)
    from agent_transaction_lab.restart_demo import recover

    assert recover(path).outcome == "unknown"
