"""Caller validation cannot replace ledger truth; no network or durable recovery."""

import hashlib
import json

import pytest

from agent_transaction_lab.models import Approval, RefundRequest
from agent_transaction_lab.oracle import evaluate_ledger
from agent_transaction_lab.scenario import ResponseLossTransport, reconcile_refund
from agent_transaction_lab.service import seeded_service


def request():
    return RefundRequest(
        intent_id="intent_demo_001",
        payment_id="payment_demo_001",
        amount_minor=2500,
        currency="INR",
        approval_id="approval_demo_001",
    )


def corrupt(operation, fault):
    if fault == "operation_key":
        return operation.model_copy(update={"operation_key": "private_marker"})
    if fault == "effect_key":
        return operation.model_copy(
            update={
                "effect": operation.effect.model_copy(update={"operation_key": "private_marker"})
            }
        )
    if fault == "hash":
        return operation.model_copy(update={"payload_hash": "private_marker"})
    if fault == "status":
        # Deliberately malformed reply; real boundary parsers must also validate.
        return operation.model_copy(update={"status": "pending"})
    changes = {
        "intent_id": "private_marker",
        "payment_id": "private_marker",
        "amount_minor": 100,
        "currency": "USD",
        "approval_id": "private_marker",
        "self_consistent_wrong_payload": 100,
    }
    field = "amount_minor" if fault == "self_consistent_wrong_payload" else fault
    payload = operation.effect.request.model_copy(update={field: changes[fault]})
    result = operation.model_copy(
        update={"effect": operation.effect.model_copy(update={"request": payload})}
    )
    if fault == "self_consistent_wrong_payload":
        digest = hashlib.sha256(
            json.dumps(payload.model_dump(), sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        result = result.model_copy(update={"payload_hash": digest})
    return result


@pytest.mark.parametrize("path", ["acknowledgement", "queried_status"])
@pytest.mark.parametrize(
    "fault",
    [
        "operation_key",
        "effect_key",
        "hash",
        "status",
        "intent_id",
        "payment_id",
        "amount_minor",
        "currency",
        "approval_id",
        "self_consistent_wrong_payload",
    ],
)
def test_malformed_reply_remains_unknown_with_original_key_and_exact_call_bounds(path, fault):
    calls = []

    class CorruptedReply(ResponseLossTransport):
        def refund(self, key, payload):
            calls.append(("refund", key, payload))
            if path == "queried_status":
                return super().refund(key, payload)
            self.refund_attempts += 1
            return corrupt(self.service.refund(key, payload), fault)

        def operation(self, key):
            calls.append(("status", key))
            return corrupt(super().operation(key), fault)

    service = seeded_service()
    payload = request()
    transport = CorruptedReply(service)
    result = reconcile_refund(transport, "stable_key", payload)
    assert result.outcome == "unknown" and result.operation is None
    assert result.events[-1] == "status_mismatch"
    assert result.evidence[-2].kind == "status_mismatch"
    assert result.evidence[-1].kind == "final_outcome"
    assert all(e.outcome == "unknown" for e in result.evidence)
    assert [e.sequence for e in result.evidence] == list(range(1, len(result.evidence) + 1))
    assert "private_marker" not in result.model_dump_json()
    expected_calls = [("refund", "stable_key", payload)]
    if path == "queried_status":
        expected_calls.append(("status", "stable_key"))
    assert calls == expected_calls
    assert transport.refund_attempts == 1
    assert transport.status_queries == (1 if path == "queried_status" else 0)
    # Forged envelopes did not mutate actual service state or create a second effect.
    ledger = service.ledger()
    stored = service.operation("stable_key")
    assert stored.effect.request == payload and stored.effect.operation_key == "stable_key"
    assert len(ledger.effects) == 1
    assert ledger.refunded_minor == 2500 and ledger.remaining_minor == 7500
    assert evaluate_ledger(ledger, (Approval(**payload.model_dump()),), (stored,)).consistent


@pytest.mark.parametrize("path", ["acknowledgement", "queried_status"])
def test_valid_reply_still_commits_with_unchanged_call_and_evidence_contract(path):
    class DirectAcknowledgement(ResponseLossTransport):
        def refund(self, key, payload):
            self.refund_attempts += 1
            return self.service.refund(key, payload)

    service = seeded_service()
    transport = (
        DirectAcknowledgement(service)
        if path == "acknowledgement"
        else ResponseLossTransport(service)
    )
    payload = request()
    result = reconcile_refund(transport, "stable_key", payload)
    assert result.outcome == "committed" and result.operation == service.operation("stable_key")
    assert transport.refund_attempts == 1
    assert transport.status_queries == (0 if path == "acknowledgement" else 1)
    assert result.evidence[-1].outcome == "committed"
    assert result.events[-1] == (
        "refund_acknowledged" if path == "acknowledgement" else "status_reconciled"
    )
    assert len(service.ledger().effects) == 1
