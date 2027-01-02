"""Exercise pre/post-commit process exits and recovery against a new local fixture."""

import argparse
import os
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from agent_transaction_lab import restart_store
from agent_transaction_lab.oracle import evaluate_ledger

Fault = Literal["before-commit", "after-commit"]
DB_NAME = "fake-refund.sqlite3"


class RecoveryReceipt(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    initial_status: Literal["committed", "not_found"]
    retry_attempts: Literal[0, 1]
    outcome: Literal["committed", "unknown"]


class RestartReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    schema_version: Literal[1] = 1
    scenario_id: Literal["restart_before_commit_v1", "restart_after_commit_v1"]
    initial_worker_exit: int
    initial_status: Literal["committed", "not_found"]

    initial_ledger_effect_count: int
    initial_refunded_minor: int
    initial_ledger_assertions_passed: bool
    outcome: Literal["committed", "unknown"]
    refund_attempts: int
    status_queries: int
    ledger_effect_count: int
    refunded_minor: int
    remaining_minor: int
    ledger_assertions_passed: bool
    recovery_policy_passed: bool


def recover(path: Path) -> RecoveryReceipt:
    """Only the original persisted intent is eligible for a retry."""
    key, request = restart_store.original_intent(path)
    result = restart_store.lookup(path, key)
    status: Literal["committed", "not_found"] = "committed"
    retries: Literal[0, 1] = 0
    if result is None:
        status, retries = "not_found", 1
        result = restart_store.apply_refund(path, key, request)
    return RecoveryReceipt(
        initial_status=status,
        retry_attempts=retries,
        outcome="committed" if restart_store.matches(result, key, request) else "unknown",
    )


def _run_worker(folder: Path, role: str) -> subprocess.CompletedProcess[str]:
    # Use the same interpreter and source tree, but a different working directory
    # and process for each worker. The worker always opens only the fixed fixture.
    source = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(source), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run(
        [sys.executable, "-m", "agent_transaction_lab.restart_demo", "--worker", role],
        cwd=folder,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def run_demo(fault: Fault) -> RestartReport:
    # Use the chosen project directory rather than an OS temp drive; only this
    # freshly allocated directory is removed after the demo finishes.
    with tempfile.TemporaryDirectory(prefix=".ndt-demo-", dir=Path.cwd()) as directory:
        folder = Path(directory)
        path = folder / DB_NAME
        restart_store.create_fixture(path)
        initial = _run_worker(folder, fault)
        if initial.returncode != 23 or initial.stdout or initial.stderr:
            raise RuntimeError("Expected the first worker to exit without a receipt")

        # Inspect the independent rows before a retry can hide a failed first commit.
        initial_ledger, initial_approvals, initial_ops = restart_store.inspect(path)
        initial_integrity = evaluate_ledger(initial_ledger, initial_approvals, initial_ops)
        initial_count = 0 if fault == "before-commit" else 1

        recovered = _run_worker(folder, "recover")
        if recovered.returncode != 0 or recovered.stderr:
            raise RuntimeError("Recovery worker failed; no confirmed result")
        receipt = RecoveryReceipt.model_validate_json(recovered.stdout)

        ledger, approvals, operations = restart_store.inspect(path)
        integrity = evaluate_ledger(ledger, approvals, operations)
        expected_status = "not_found" if fault == "before-commit" else "committed"
        expected_retries = 1 if fault == "before-commit" else 0
        return RestartReport(
            scenario_id="restart_before_commit_v1"
            if fault == "before-commit"
            else "restart_after_commit_v1",
            initial_worker_exit=initial.returncode,
            initial_status=receipt.initial_status,
            initial_ledger_effect_count=len(initial_ledger.effects),
            initial_refunded_minor=initial_ledger.refunded_minor,
            initial_ledger_assertions_passed=(
                initial_integrity.consistent
                and len(initial_ledger.effects) == initial_count
                and initial_ledger.refunded_minor == initial_count * 2500
                and initial_ledger.remaining_minor == 10000 - initial_count * 2500
            ),
            outcome=receipt.outcome,
            refund_attempts=1 + receipt.retry_attempts,
            status_queries=1,
            ledger_effect_count=len(ledger.effects),
            refunded_minor=ledger.refunded_minor,
            remaining_minor=ledger.remaining_minor,
            ledger_assertions_passed=(
                integrity.consistent
                and len(ledger.effects) == 1
                and ledger.refunded_minor == 2500
                and ledger.remaining_minor == 7500
                and ledger.effects[0].operation_key == restart_store.KEY
            ),
            recovery_policy_passed=(
                receipt.initial_status == expected_status
                and receipt.retry_attempts == expected_retries
                and receipt.outcome == "committed"
            ),
        )


def main(argv: Sequence[str] = ()) -> None:
    parser = argparse.ArgumentParser(
        description="Restart a fake-refund worker around a local SQLite transaction.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--fault", choices=("before-commit", "after-commit"), default="after-commit"
    )
    parser.add_argument(
        "--worker", choices=("before-commit", "after-commit", "recover"), help=argparse.SUPPRESS
    )
    args = parser.parse_args(argv)
    if args.worker is not None:
        path = Path.cwd() / DB_NAME
        if args.worker == "recover":
            print(recover(path).model_dump_json())
        else:
            key, request = restart_store.original_intent(path)
            restart_store.apply_refund(path, key, request, exit_at=args.worker)
        return

    report = run_demo(args.fault)
    print(report.model_dump_json(indent=2))
    if not (
        report.initial_ledger_assertions_passed
        and report.ledger_assertions_passed
        and report.recovery_policy_passed
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
