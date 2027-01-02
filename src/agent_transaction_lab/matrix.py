"""Run the seven fixed offline fixtures and compare them to explicit expectations."""

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from typing import Literal

from agent_transaction_lab import before_execution, restart_demo, scenario

Report = scenario.ScenarioReport | restart_demo.RestartReport


@dataclass(frozen=True)
class Outcome:
    caller: Literal["committed", "unknown"]
    sends: int
    lookups: int
    effects: int
    refunded_minor: int
    remaining_minor: int


@dataclass(frozen=True)
class Case:
    scenario_id: str
    storage: Literal["memory", "sqlite"]
    run: Callable[[], Report]
    expected: Outcome
    initial_effects: int | None = None


@dataclass(frozen=True)
class Result:
    scenario_id: str
    storage: str
    expected: Outcome
    observed: Outcome | None
    ledger_checks_passed: bool
    passed: bool
    failure: str | None


def cases() -> tuple[Case, ...]:
    # Expectations are fixed independently of the controller's responses.
    return (
        Case(
            "lost_response_after_commit_v1",
            "memory",
            scenario.run_demo,
            Outcome("committed", 1, 1, 1, 2500, 7500),
        ),
        Case(
            "lost_refund_and_status_v1",
            "memory",
            lambda: scenario.run_demo(lose_status_reply=True),
            Outcome("unknown", 1, 1, 1, 2500, 7500),
        ),
        Case(
            "timeout_before_execution_v1",
            "memory",
            before_execution.run_demo,
            Outcome("committed", 2, 1, 1, 2500, 7500),
        ),
        Case(
            "timeout_before_execution_lost_retry_reply_v1",
            "memory",
            lambda: before_execution.run_demo(lose_retry_reply=True),
            Outcome("unknown", 2, 1, 1, 2500, 7500),
        ),
        Case(
            "timeout_before_execution_status_unavailable_v1",
            "memory",
            lambda: before_execution.run_demo(status_unavailable=True),
            Outcome("unknown", 1, 1, 0, 0, 10000),
        ),
        Case(
            "restart_before_commit_v1",
            "sqlite",
            lambda: restart_demo.run_demo("before-commit"),
            Outcome("committed", 2, 1, 1, 2500, 7500),
            initial_effects=0,
        ),
        Case(
            "restart_after_commit_v1",
            "sqlite",
            lambda: restart_demo.run_demo("after-commit"),
            Outcome("committed", 1, 1, 1, 2500, 7500),
            initial_effects=1,
        ),
    )


def check_case(case: Case) -> Result:
    try:
        report = case.run()
        observed = Outcome(
            caller=report.outcome,
            sends=report.refund_attempts,
            lookups=report.status_queries,
            effects=report.ledger_effect_count,
            refunded_minor=report.refunded_minor,
            remaining_minor=report.remaining_minor,
        )
        ledger_passed = report.ledger_assertions_passed
        policy_passed = True
        is_restart = isinstance(report, restart_demo.RestartReport)
        if isinstance(report, restart_demo.RestartReport):
            initial = case.initial_effects
            ledger_passed = (
                ledger_passed
                and report.initial_ledger_assertions_passed
                and initial is not None
                and report.initial_ledger_effect_count == initial
                and report.initial_refunded_minor == initial * 2500
            )
            expected_status = "not_found" if initial == 0 else "committed"
            policy_passed = (
                report.recovery_policy_passed
                and report.initial_worker_exit == 23
                and report.initial_status == expected_status
            )
        if (case.storage == "sqlite") != is_restart:
            failure = "wrong_storage"
        elif report.scenario_id != case.scenario_id:
            failure = "wrong_scenario"
        elif observed != case.expected:
            failure = "unexpected_outcome_or_counts"
        elif not ledger_passed:
            failure = "ledger_check_failed"
        elif not policy_passed:
            failure = "recovery_policy_failed"
        else:
            failure = None
    except Exception:
        # No raw exception or database payload should enter a shareable report.
        observed = None
        ledger_passed = False
        failure = "execution_failed"
    return Result(
        scenario_id=case.scenario_id,
        storage=case.storage,
        expected=case.expected,
        observed=observed,
        ledger_checks_passed=ledger_passed,
        passed=failure is None,
        failure=failure,
    )


def run_matrix() -> tuple[Result, ...]:
    return tuple(check_case(case) for case in cases())


def print_table(results: tuple[Result, ...]) -> None:
    print("Fake refunds only. This is a fixed fixture check, not a model benchmark.")
    print(f"{'Scenario':52} {'Caller':10} {'Sends':5} {'Lookups':7} {'Effects':7} {'Verdict'}")
    for result in results:
        observed = result.observed
        if observed is None:
            print(f"{result.scenario_id:52} {'-':10} {'-':>5} {'-':>7} {'-':>7} FAIL")
        else:
            print(
                f"{result.scenario_id:52} {observed.caller:10} {observed.sends:5} "
                f"{observed.lookups:7} {observed.effects:7} "
                f"{'PASS' if result.passed else 'FAIL'}"
            )
        if result.failure:
            print(f"  {result.failure}")
    passed = sum(result.passed for result in results)
    print(f"{passed}/{len(results)} expected behaviors matched.")


def main(argv: Sequence[str] = ()) -> None:
    parser = argparse.ArgumentParser(
        description="Compare fixed simulated refund scenarios.", allow_abbrev=False
    )
    parser.add_argument("--json", action="store_true", help="Print structured evidence instead.")
    args = parser.parse_args(argv)
    results = run_matrix()
    passed = sum(result.passed for result in results)
    if args.json:
        print(
            json.dumps(
                {
                    "schema_version": 1,
                    "suite": "fixed_fake_refunds_v1",
                    "cases": len(results),
                    "passed": passed,
                    "failed": len(results) - passed,
                    "results": [asdict(result) for result in results],
                },
                indent=2,
            )
        )
    else:
        print_table(results)
    if passed != len(results):
        raise SystemExit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
