"""One isolated, fixed fake refund in a SQLite file, only for the restart demo."""

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Literal

from agent_transaction_lab.models import (
    Approval,
    FakePayment,
    LedgerSnapshot,
    Operation,
    RefundEffect,
    RefundRequest,
)
from agent_transaction_lab.service import ServiceError

APPLICATION_ID = 0x4E445431
FIXTURE = RefundRequest(
    intent_id="intent_demo_001",
    payment_id="payment_demo_001",
    amount_minor=2500,
    currency="INR",
    approval_id="approval_demo_001",
)
PAYMENT = FakePayment(
    order_id="order_demo_001", payment_id="payment_demo_001", captured_minor=10000
)
KEY = "op_demo_001"

SCHEMA = """
CREATE TABLE fixture (
    slot INTEGER PRIMARY KEY CHECK(slot = 1),
    operation_key TEXT NOT NULL UNIQUE,
    request_json TEXT NOT NULL,
    payment_json TEXT NOT NULL
);
CREATE TABLE operations (
    operation_key TEXT PRIMARY KEY REFERENCES fixture(operation_key),
    payload_hash TEXT NOT NULL
);
CREATE TABLE effects (
    operation_key TEXT PRIMARY KEY REFERENCES operations(operation_key),
    effect_id TEXT NOT NULL UNIQUE,
    request_json TEXT NOT NULL
);
"""


def _hash(request: RefundRequest) -> str:
    return hashlib.sha256(
        json.dumps(request.model_dump(), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def create_fixture(path: Path) -> None:
    """Reserve a new file, never overwrite or seed an existing store."""
    with path.open("xb"):
        pass
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
        db.execute("PRAGMA user_version = 1")
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(SCHEMA)
        db.execute(
            "INSERT INTO fixture VALUES (1, ?, ?, ?)",
            (KEY, FIXTURE.model_dump_json(), PAYMENT.model_dump_json()),
        )


def _load_fixture(db: sqlite3.Connection) -> tuple[str, RefundRequest, FakePayment]:
    if (
        db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
        or db.execute("PRAGMA user_version").fetchone()[0] != 1
    ):
        raise ValueError("Not a version-1 restart demo store")
    row = db.execute("SELECT operation_key, request_json, payment_json FROM fixture").fetchone()
    if row is None:
        raise ValueError("Missing seeded intent")
    key, request, payment = (
        row[0],
        RefundRequest.model_validate_json(row[1]),
        FakePayment.model_validate_json(row[2]),
    )
    if (key, request, payment) != (KEY, FIXTURE, PAYMENT):
        raise ValueError("Unexpected restart demo seed")
    return key, request, payment


@contextmanager
def _connect(path: Path) -> Iterator[sqlite3.Connection]:
    # mode=rw forbids a missing store from silently becoming an empty database.
    uri = path.resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None, timeout=3)) as db:
        _load_fixture(db)
        db.execute("PRAGMA foreign_keys = ON")
        yield db


def _operation(db: sqlite3.Connection, key: str) -> Operation | None:
    row = db.execute(
        """
        SELECT o.operation_key, o.payload_hash, e.effect_id, e.request_json
        FROM operations o LEFT JOIN effects e ON e.operation_key = o.operation_key
        WHERE o.operation_key = ?
        """,
        (key,),
    ).fetchone()
    if row is None:
        return None
    if row[2] is None or row[3] is None:
        raise ValueError("Committed operation has no effect")
    return Operation(
        operation_key=row[0],
        payload_hash=row[1],
        effect=RefundEffect(
            operation_key=row[0],
            effect_id=row[2],
            request=RefundRequest.model_validate_json(row[3]),
        ),
    )


def matches(operation: Operation, key: str, request: RefundRequest) -> bool:
    return (
        operation.operation_key == key
        and operation.effect.operation_key == key
        and operation.effect.request == request
        and operation.payload_hash == _hash(request)
        and operation.status == "committed"
    )


def original_intent(path: Path) -> tuple[str, RefundRequest]:
    with _connect(path) as db:
        key, request, _ = _load_fixture(db)
        return key, request


def lookup(path: Path, key: str) -> Operation | None:
    with _connect(path) as db:
        return _operation(db, key)


def apply_refund(
    path: Path,
    key: str,
    request: RefundRequest,
    *,
    exit_at: Literal["before-commit", "after-commit"] | None = None,
) -> Operation:
    """Record both rows in one transaction, with an optional abrupt worker exit."""
    # Imported only at the boundary that deliberately ends a dedicated demo worker.
    import os

    with _connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        original_key, approved, _ = _load_fixture(db)
        if key != original_key or request != approved:
            raise ServiceError(409, "The original approved key and payload are required")
        result = _operation(db, key)
        if result is not None:
            if not matches(result, key, request):
                raise ValueError("Stored operation does not match the seeded intent")
        else:
            db.execute("INSERT INTO operations VALUES (?, ?)", (key, _hash(request)))
            db.execute(
                "INSERT INTO effects VALUES (?, ?, ?)",
                (key, "refund_demo_001", request.model_dump_json()),
            )
            result = _operation(db, key)
            if result is None:
                raise RuntimeError("Missing inserted operation")
        if exit_at == "before-commit":
            os._exit(23)  # Exit without COMMIT, connection cleanup or acknowledgement.
        db.commit()
        if exit_at == "after-commit":
            os._exit(23)  # Commit returned; the caller gets no receipt.
        return result


def inspect(path: Path) -> tuple[LedgerSnapshot, tuple[Approval, ...], tuple[Operation, ...]]:
    """Read separate stored effect and operation rows, without trusting worker replies."""
    with _connect(path) as db:
        db.execute("BEGIN")
        _, request, payment = _load_fixture(db)
        effects = tuple(
            RefundEffect(
                operation_key=key,
                effect_id=effect_id,
                request=RefundRequest.model_validate_json(payload),
            )
            for key, effect_id, payload in db.execute(
                "SELECT operation_key, effect_id, request_json FROM effects ORDER BY effect_id"
            )
        )
        by_key = {effect.operation_key: effect for effect in effects}
        operations = tuple(
            Operation(operation_key=key, payload_hash=digest, effect=by_key[key])
            for key, digest in db.execute("SELECT operation_key, payload_hash FROM operations")
        )
        refunded = sum(effect.request.amount_minor for effect in effects)
        return (
            LedgerSnapshot(
                payment=payment,
                refunded_minor=refunded,
                remaining_minor=payment.captured_minor - refunded,
                effects=effects,
            ),
            (Approval(**request.model_dump()),),
            operations,
        )
