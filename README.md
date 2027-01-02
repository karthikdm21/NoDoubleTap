# NoDoubleTap

Agent Transaction Lab: a local learning project for testing simulated transaction behavior. No real money or customer accounts are used.

## Current scope

Implemented: a FastAPI app factory, health endpoint, strict Pydantic contracts and a deterministic in-memory refund service. Amounts are integer minor units (10000 INR paise = INR 100). One seeded payment has a capture of 10000 and approval for one refund of 2500.

Routes:

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Identify the running simulation |
| POST | `/sim/refunds` | Submit the seeded fake refund with an `Idempotency-Key` header |
| GET | `/sim/operations/{key}` | Read a committed operation; a valid key with no record returns 404 |
| GET | `/sim/ledger` | Inspect actual in-memory effects and remaining balance |

The refund header and status lookup both accept keys of 1 to 80 characters: ASCII letters, digits, underscores or hyphens. A malformed key such as `typo.key` returns 422. A valid key with no record returns 404.

The same key and payload replay the original result. Conflicting payloads or a new key for an already committed intent return 409. Seeded approval must match the exact request; denied requests return 403. Invalid fields return 422, and unknown payments return 404.

## Limits of this foundation

Default HTTP state disappears on restart or reload. Run **one worker only**: the lock serializes threads in one process, not multiple servers. The HTTP service has no database transaction or durable exactly-once guarantee. Only committed operations are stored; denied attempts are not yet an operation history. Scripted timeout demos use the in-memory fake refund service. A separate disposable SQLite experiment tests two worker-exit/recovery cases; it does not add persistence to HTTP or validate PostgreSQL. No run isolation API, general fault engine, LangGraph, hosted LLM, frontend or production authentication exists yet. Seeded approval IDs are test fixtures, not secrets or real user authorization. Use loopback only.

Tests examine the ledger rather than trusting a success message. They cover validation, authorization, replay, conflicts, instance isolation, concurrent replays and competing refunds exceeding the capture. These are in-process tests, not crash-recovery tests.

## Windows PowerShell setup

Run from the repository root with Python 3.10 or newer:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn agent_transaction_lab.main:create_app --factory --app-dir src --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/docs or http://127.0.0.1:8000/health. Stop with Ctrl+C.

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m mypy
.\.venv\Scripts\python.exe -m pip check
```

No environment variables or API keys are needed. Planning documents, local learning notes and virtual environments are intentionally ignored by Git.

## Try the fake refund

With the server running, open a second PowerShell window:

```powershell
$body = @{
    intent_id = 'intent_demo_001'
    payment_id = 'payment_demo_001'
    amount_minor = 2500
    currency = 'INR'
    approval_id = 'approval_demo_001'
} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/sim/refunds' -ContentType 'application/json' -Headers @{'Idempotency-Key'='op_demo_001'} -Body $body
Invoke-RestMethod -Uri 'http://127.0.0.1:8000/sim/ledger'
```

Repeat the POST unchanged: the ledger still has one effect, 2500 refunded and 7500 remaining. Restart the app to reset the demo. The same flow is available through `/docs`.

## Reading the code

- `src/agent_transaction_lab/main.py`: HTTP routes and error mapping.
- `models.py`: strict, immutable data contracts. Strings, floats and booleans cannot silently become money amounts.
- `service.py`: seeded fake payment, approvals, operation lookup and ledger changes.
- `tests/`: HTTP contract tests and direct service concurrency checks.

Tested on Windows with Python 3.10.0. `requirements-dev.txt` records the exact dependency set resolved and tested locally; it is a development snapshot, not a cross-platform lock with hashes. `pip check` validates installed dependency metadata. Source files are checked with strict mypy; tests are checked by pytest and Ruff.

Known dependency warning: the installed Starlette TestClient deprecates its HTTPX compatibility path. Tests currently pass with the pinned HTTPX version. The warning is intentionally visible; a future dependency update should migrate the test transport and rerun the suite.

## Compare the two timeout demos

Both commands start with a fresh **fake** balance of INR 100. Run them from the
repository root after setup; no server, API key or database is needed.

```powershell
$env:PYTHONPATH = 'src'
.\.venv\Scripts\python.exe -m agent_transaction_lab.scenario
.\.venv\Scripts\python.exe -m agent_transaction_lab.before_execution
```

| Where the simulated timeout happens | What the caller sees on lookup | Refund attempts | Ledger effects |
| --- | --- | ---: | ---: |
| After the service commits | Committed: stop without sending again | 1 | 1 |
| Before the service receives the request | Not found: retry once with the original key and payload | 2 | 1 |

Compare `refund_attempts` with `ledger_effect_count` in the two JSON reports.
Two attempts do **not** mean two refunds: each demo ends with 2500 paise refunded
and 7500 paise remaining. A not-found reply alone does not prove nothing happened.
The same-key retry relies on this simulator's idempotency guarantee, not on that reply.

The JSON separates the caller's `outcome` from the inspector's
`ledger_assertions_passed`. A refund can be on the fake ledger even if the caller
never got confirmation. Both commands still print the report in that case but
exit with code 1; exit 0 requires a confirmed outcome **and** passing ledger checks.

These are two independent simulations, not a restart of one transaction. To see
what happens when the retry commits but its reply is lost, add the optional flag:

```powershell
.\.venv\Scripts\python.exe -m agent_transaction_lab.before_execution --lose-retry-reply
```

Exit 1 is expected; the two attempts still create just one fake refund.

To see an unknown outcome with **no refund**, use `--status-unavailable` instead of
`--lose-retry-reply` in the same command.
The first send never executes and the lookup times out. The caller stops without retrying;
only the inspector can see that all 10000 paise remain. See
[Timeout before execution](docs/timeout-before-execution.md).

References used for the foundation: [FastAPI testing](https://fastapi.tiangolo.com/tutorial/testing/), [Pydantic strict mode](https://docs.pydantic.dev/latest/concepts/strict_mode/) and [FastAPI server startup](https://fastapi.tiangolo.com/deployment/manually/).

## Run the offline scenario matrix

Run all seven fixed simulated cases in one command:

```powershell
$env:PYTHONPATH = 'src'
.\.venv\Scripts\python.exe -m agent_transaction_lab.matrix
.\.venv\Scripts\python.exe -m agent_transaction_lab.matrix --json
```

Five cases use the in-memory service and two use disposable SQLite files.
The report compares each caller outcome, send and lookup count, actual effect
count and balance to fixed expectations. A correctly reported unknown outcome
can be a PASS; it does not mean the refund was confirmed. Expect seven passing
cases, including three unknown caller outcomes. Exit 1 means at least one
case failed. This is reproducible fixture coverage, not a model-accuracy,
latency or production reliability benchmark.

## Restart a fake refund worker

The optional local SQLite experiment starts a real child process that exits
without a receipt before or after its transaction commits. A fresh process
recovers using the same persisted approved operation key.

```powershell
$env:PYTHONPATH = 'src'
.\.venv\Scripts\python.exe -m agent_transaction_lab.restart_demo --fault before-commit
.\.venv\Scripts\python.exe -m agent_transaction_lab.restart_demo --fault after-commit
```

Before commit: zero effects after the first process exits; one retry yields
one effect. After commit: one effect already exists; the recovery process
does not resend. Both end with 2500 paise refunded and 7500 remaining.
See [Local restart experiment](docs/restart-demo.md) for limitations.

## Response lost after commit scenario

Run this in PowerShell from the repository root (no server required):

```powershell
$env:PYTHONPATH = 'src'
.\.venv\Scripts\python.exe -m agent_transaction_lab.scenario
```

The script prints one valid, indented JSON document with schema_version 1, a fixed scenario identifier, final outcome, ordered evidence, call counts, ledger totals and ledger_assertions_passed. Expected counts: one refund attempt, one status query, one effect of 2500 and 7500 remaining.

`scenario.py` wraps the existing service in a sequential in-process transport. On its first successful refund call, it lets the service record the effect and then raises a simulated timeout instead of delivering the result. A scripted controller catches that timeout, marks the outcome unknown and queries the original operation key once. It never sends a second refund. A failed or mismatched status query stays unknown; it never creates a new key. Replaying the same key is separately tested to preserve one effect.

The wrapper is deterministic: each new instance hides its first successful response, with no timing sleeps or random faults. Rejected requests do not consume the fault. This is an exception-based simulation of response loss, not a dropped network packet, real timeout, process kill, agent or restart-recovery demonstration. The HTTP API is unchanged. The wrapper is for sequential scenario execution; the underlying service's existing thread tests remain in place.

### Try losing the status reply too

From the same PowerShell window with `PYTHONPATH` set to `src`:

```powershell
.\.venv\Scripts\python.exe -m agent_transaction_lab.scenario --lose-status-reply
$LASTEXITCODE
```

The fake service commits the refund, but neither the refund reply nor the status reply
reaches the caller. Look for `"outcome": "unknown"`, one refund attempt and one status
query. The caller stops rather than sending another refund. The independent in-memory
ledger still shows one effect of 2500 paise and 7500 remaining. Exit code **1** is
expected: an intact ledger does not mean that the caller received confirmation.

## Structured scenario evidence

Each event has a sequence number, kind, logical attempt number and caller-known outcome. The normal order is `refund_attempt`, `response_lost`, `status_query`, `status_reconciled`, `final_outcome`. The outcome stays unknown through the query. Unavailable or mismatched status ends in unknown with a corresponding evidence event. The legacy string events remain available to existing Python callers.

The report contains only selected summary fields: no request bodies, approval IDs, raw operation objects, environment variables or exception messages. Sequence numbers express order, not elapsed time. The fixed scenario identifier is not a globally unique run ID. This small demo has no durable event log or general run registry.

Export the output to the already ignored local notes folder:

```powershell
$env:PYTHONPATH = 'src'
.\.venv\Scripts\python.exe -m agent_transaction_lab.scenario | Set-Content -Encoding utf8 local-notes/scenario-result.json
Get-Content -Raw local-notes/scenario-result.json | ConvertFrom-Json
```

The JSON file is evidence output only; it cannot restore service state. Repeating the fresh fixed demo produces the same report. Ledger assertions are separate from the controller outcome and do not establish production correctness.
