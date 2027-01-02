"""The matrix passes expected unknowns, but not an unexpected success or effect."""

import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from agent_transaction_lab import matrix, scenario

ROOT = Path(__file__).resolve().parents[1]


def test_cli_runs_all_seven_cases_including_real_restart_workers(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "agent_transaction_lab.matrix", "--json"],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True,
        text=True,
        timeout=70,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert (data["cases"], data["passed"], data["failed"]) == (7, 7, 0)
    by_id = {row["scenario_id"]: row for row in data["results"]}
    assert len(by_id) == 7
    assert set(by_id) == {case.scenario_id for case in matrix.cases()}
    assert all(row["passed"] and row["ledger_checks_passed"] for row in by_id.values())
    assert sum(row["observed"]["caller"] == "unknown" for row in by_id.values()) == 3
    assert by_id["timeout_before_execution_status_unavailable_v1"]["observed"]["effects"] == 0
    assert by_id["lost_refund_and_status_v1"]["observed"]["effects"] == 1
    assert by_id["restart_before_commit_v1"]["observed"]["sends"] == 2
    assert by_id["restart_after_commit_v1"]["observed"]["sends"] == 1
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("change", "failure"),
    [
        ({"outcome": "committed"}, "unexpected_outcome_or_counts"),
        ({"refund_attempts": 2}, "unexpected_outcome_or_counts"),
        ({"ledger_effect_count": 0}, "unexpected_outcome_or_counts"),
        ({"ledger_assertions_passed": False}, "ledger_check_failed"),
        ({"scenario_id": "lost_response_after_commit_v1"}, "wrong_scenario"),
    ],
)
def test_matrix_detects_misleading_report(change, failure):
    case = matrix.cases()[1]
    healthy = scenario.run_demo(lose_status_reply=True)
    assert matrix.check_case(case).passed
    broken = replace(case, run=lambda: healthy.model_copy(update=change))
    result = matrix.check_case(broken)
    assert not result.passed and result.failure == failure


def test_execution_error_remains_a_failed_case_without_raw_message(monkeypatch, capsys):
    def broken():
        raise RuntimeError("private_fixture_marker")

    case = replace(matrix.cases()[0], run=broken)
    failure = matrix.check_case(case)
    assert not failure.passed and failure.observed is None
    assert failure.failure == "execution_failed"
    healthy = matrix.check_case(matrix.cases()[1])
    monkeypatch.setattr(matrix, "run_matrix", lambda: (failure, healthy))
    with pytest.raises(SystemExit) as exc:
        matrix.main(["--json"])
    assert exc.value.code == 1
    output = capsys.readouterr().out
    assert "private_fixture_marker" not in output
    assert json.loads(output)["passed"] == 1


def test_table_distinguishes_caller_uncertainty_from_effects(capsys):
    row = matrix.check_case(matrix.cases()[1])
    matrix.print_table((row,))
    output = capsys.readouterr().out
    assert "unknown" in output and "PASS" in output and "1/1" in output


def test_restart_row_requires_real_restart_report_and_initial_ledger_evidence():
    from agent_transaction_lab.restart_demo import RestartReport

    case = matrix.cases()[-1]
    fake_memory = scenario.run_demo().model_copy(update={"scenario_id": case.scenario_id})
    wrong_type = matrix.check_case(replace(case, run=lambda: fake_memory))
    assert not wrong_type.passed and wrong_type.failure == "wrong_storage"
    healthy = RestartReport(
        scenario_id="restart_after_commit_v1",
        initial_worker_exit=23,
        initial_status="committed",
        initial_ledger_effect_count=1,
        initial_refunded_minor=2500,
        initial_ledger_assertions_passed=True,
        outcome="committed",
        refund_attempts=1,
        status_queries=1,
        ledger_effect_count=1,
        refunded_minor=2500,
        remaining_minor=7500,
        ledger_assertions_passed=True,
        recovery_policy_passed=True,
    )
    assert matrix.check_case(replace(case, run=lambda: healthy)).passed
    broken = healthy.model_copy(update={"initial_ledger_effect_count": 0})
    result = matrix.check_case(replace(case, run=lambda: broken))
    assert not result.passed and result.failure == "ledger_check_failed"
