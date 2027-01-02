# Local restart experiment

This is an isolated SQLite-file experiment with the same **fake** refund of
2500 paise from a 10000-paise capture. It doesn't replace the PostgreSQL
adapter, migrate a database, change the HTTP service, or run a real payment.
It uses Python's standard-library sqlite3 and the existing model contracts.

From the repository root:

```powershell
$env:PYTHONPATH = 'src'
.\.venv\Scripts\python.exe -m agent_transaction_lab.restart_demo --fault before-commit
.\.venv\Scripts\python.exe -m agent_transaction_lab.restart_demo --fault after-commit
```

Both commands create a new temporary directory in the working directory,
seed the approved payload and operation key before starting the worker, and
remove only their own temporary directory on normal completion. Run from a
writable project directory on D:. No account, server, or credentials are
needed. The fixture refuses to open a missing or unrelated database as a
new run.

| Fault | Stored effects after first worker exits | Recovery lookup | Total refund attempts | Final effects |
| --- | ---: | --- | ---: | ---: |
| Before commit | 0 | Not found | 2 | 1 |
| After commit | 1 | Committed | 1 | 1 |

The separate first process writes the fake operation and effect using one SQLite
transaction. It exits without returning a receipt (code 23), either before
committing or just after commit returns. The parent independently reads the
stored rows before starting a fresh recovery process. That process reads the
persisted approved key and payload, queries the same key, and sends at most one
same-key refund if no operation exists. The store rejects changed requests and
keys and enforces one committed effect per key.

After recovery, the parent again examines stored operation and effect rows,
not the worker's success message. Both final ledgers should contain one refund
with 7500 paise remaining. The JSON separates initial and final ledger checks
from the caller's decision. A successful experiment exits 0; an unexpected
ledger or recovery policy exits 1.

This proves two controlled worker-exit cases with a disposable local SQLite
fixture, including rollback of an uncommitted transaction after a process exits.
It is not a power-loss or storage-device crash test, a general durable agent
checkpoint, a PostgreSQL test, a real payment system, or an exactly-once
guarantee across distributed systems. The existing four opt-in PostgreSQL tests
remain a separate acceptance requirement.
