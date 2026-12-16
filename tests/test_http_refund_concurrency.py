"""Exercise competing authorized fake refunds through the HTTP entry point."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from httpx import Response

from agent_transaction_lab.main import create_app
from agent_transaction_lab.models import Approval, FakePayment
from agent_transaction_lab.service import FakeTransactionService


@pytest.mark.parametrize("shared_key", [False, True], ids=["capture-limit", "key-conflict"])
def test_competing_approved_refunds_commit_one_consistent_effect(shared_key: bool) -> None:
    payment = FakePayment(
        payment_id="fake_payment_race", order_id="fake_order_race", captured_minor=10000
    )
    approvals = tuple(
        Approval(
            intent_id=f"fake_intent_{index}",
            payment_id=payment.payment_id,
            amount_minor=amount,
            currency="INR",
            approval_id=f"fake_approval_{index}",
        )
        for index, amount in enumerate((6000, 7000))
    )
    keys = ("fake_refund_a", "fake_refund_a" if shared_key else "fake_refund_b")
    app = create_app(FakeTransactionService(payment, approvals))
    ready = Barrier(2, timeout=10)

    def submit(index: int) -> Response:
        with TestClient(app) as client:
            ready.wait()
            return client.post(
                "/sim/refunds",
                headers={"Idempotency-Key": keys[index]},
                json=approvals[index].model_dump(),
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, range(2)))

    statuses = [response.status_code for response in results]
    assert sorted(statuses) == [200, 409]
    winner = statuses.index(200)
    loser = 1 - winner
    operation = results[winner].json()
    amount = approvals[winner].amount_minor
    assert operation["effect"]["request"] == approvals[winner].model_dump()
    assert operation["operation_key"] == keys[winner]

    with TestClient(app) as client:
        found = client.get(f"/sim/operations/{keys[winner]}")
        assert found.status_code == 200
        assert found.json() == operation
        if not shared_key:
            assert client.get(f"/sim/operations/{keys[loser]}").status_code == 404

        replay = client.post(
            "/sim/refunds",
            headers={"Idempotency-Key": keys[winner]},
            json=approvals[winner].model_dump(),
        )
        assert replay.status_code == 200
        assert replay.json() == operation

        ledger_response = client.get("/sim/ledger")
        assert ledger_response.status_code == 200
        ledger = ledger_response.json()
        assert ledger["effects"] == [operation["effect"]]
        assert ledger["refunded_minor"] == amount
        assert ledger["remaining_minor"] == payment.captured_minor - amount
