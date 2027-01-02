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


def test_lost_status_reply_command_stops_without_sending_another_refund():
    result = subprocess.run(
        [sys.executable, "-m", "agent_transaction_lab.scenario", "--lose-status-reply"],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": "src"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 1
    report = json.loads(result.stdout)
    assert report["scenario_id"] == "lost_refund_and_status_v1"
    assert report["outcome"] == "unknown"
    assert (report["refund_attempts"], report["status_queries"]) == (1, 1)
    assert (report["ledger_effect_count"], report["refunded_minor"]) == (1, 2500)
    assert report["remaining_minor"] == 7500
    assert report["ledger_assertions_passed"] is True
    assert [event["kind"] for event in report["evidence"]] == [
        "refund_attempt",
        "response_lost",
        "status_query",
        "status_unresolved",
        "final_outcome",
    ]
    assert all(event["outcome"] == "unknown" for event in report["evidence"])


@pytest.mark.parametrize("demo", ["scenario", "before_execution"])
def test_unconfirmed_refund_exits_nonzero_even_when_ledger_is_correct(demo, monkeypatch, capsys):
    # Each fault happens after the real (in-memory) commit, before confirmation reaches the caller.
    from agent_transaction_lab import before_execution, scenario

    if demo == "scenario":
        module = scenario

        class MissingStatus(scenario.ResponseLossTransport):
            def operation(self, key):
                super().operation(key)
                raise TimeoutError("fixture")

        monkeypatch.setattr(module, "ResponseLossTransport", MissingStatus)
    else:
        module = before_execution

        class MissingRetryReply(before_execution.BeforeExecutionTimeoutTransport):
            def refund(self, key, request):
                super().refund(key, request)
                raise TimeoutError("fixture")

        monkeypatch.setattr(module, "BeforeExecutionTimeoutTransport", MissingRetryReply)

    with pytest.raises(SystemExit) as stopped:
        module.main()
    assert stopped.value.code == 1
    report = json.loads(capsys.readouterr().out)
    assert report["outcome"] == "unknown"
    assert report["ledger_assertions_passed"] is True
    assert (report["ledger_effect_count"], report["remaining_minor"]) == (1, 7500)


def test_lost_retry_reply_command_stops_at_two_attempts():
    result = subprocess.run(
        [sys.executable, "-m", "agent_transaction_lab.before_execution", "--lose-retry-reply"],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": "src"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 1
    report = json.loads(result.stdout)
    assert report["scenario_id"] == "timeout_before_execution_lost_retry_reply_v1"
    assert report["outcome"] == "unknown"
    assert (report["refund_attempts"], report["status_queries"]) == (2, 1)
    assert (report["ledger_effect_count"], report["refunded_minor"]) == (1, 2500)
    assert report["remaining_minor"] == 7500 and report["ledger_assertions_passed"]
    assert [e["kind"] for e in report["evidence"]] == [
        "refund_attempt",
        "response_lost",
        "status_query",
        "status_not_found",
        "refund_attempt",
        "response_lost",
        "retry_exhausted",
        "final_outcome",
    ]
    assert [e["attempt"] for e in report["evidence"]] == [1, 1, 1, 1, 2, 2, 2, 2]
    assert all(e["outcome"] == "unknown" for e in report["evidence"])


def test_before_execution_command_rejects_misspelled_option():
    result = subprocess.run(
        [sys.executable, "-m", "agent_transaction_lab.before_execution", "--lose-rettry-reply"],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": "src"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 2
    assert not result.stdout and "unrecognized arguments" in result.stderr


def test_unavailable_lookup_before_execution_leaves_the_entire_fake_balance():
    result = subprocess.run(
        [sys.executable, "-m", "agent_transaction_lab.before_execution", "--status-unavailable"],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": "src"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 1
    report = json.loads(result.stdout)
    assert report["scenario_id"] == "timeout_before_execution_status_unavailable_v1"
    assert report["outcome"] == "unknown"
    assert (report["refund_attempts"], report["status_queries"]) == (1, 1)
    assert (report["ledger_effect_count"], report["refunded_minor"]) == (0, 0)
    assert report["remaining_minor"] == 10000 and report["ledger_assertions_passed"]
    assert [event["kind"] for event in report["evidence"]] == [
        "refund_attempt",
        "response_lost",
        "status_query",
        "status_unresolved",
        "final_outcome",
    ]
    assert all(e["attempt"] == 1 and e["outcome"] == "unknown" for e in report["evidence"])


def test_unavailable_lookup_and_lost_retry_reply_are_mutually_exclusive():
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "agent_transaction_lab.before_execution",
            "--status-unavailable",
            "--lose-retry-reply",
        ],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": "src"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 2
    assert not result.stdout and "not allowed with argument" in result.stderr
