"""Run the documented commands as a user would; each gets a fresh in-memory ledger."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("module", "scenario_id", "attempts", "decision"),
    [
        ("scenario", "lost_response_after_commit_v1", 1, "status_reconciled"),
        ("before_execution", "timeout_before_execution_v1", 2, "status_not_found"),
    ],
)
def test_fixed_demo_commands(module, scenario_id, attempts, decision):
    result = subprocess.run(
        [sys.executable, "-m", f"agent_transaction_lab.{module}"],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": "src"},
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    report = json.loads(result.stdout)
    assert report["scenario_id"] == scenario_id
    assert report["outcome"] == "committed"
    assert report["ledger_assertions_passed"] is True
    assert (report["refund_attempts"], report["status_queries"]) == (attempts, 1)
    assert (report["ledger_effect_count"], report["refunded_minor"]) == (1, 2500)
    assert report["remaining_minor"] == 7500
    assert decision in [event["kind"] for event in report["evidence"]]
