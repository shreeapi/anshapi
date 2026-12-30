import asyncio
import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import func, select

from app.models import Account, LedgerEntry, LedgerTxn, Order, Subscription, now
from app.services import ledger, payments, shreepay
from tests.factory import make_api


@pytest.fixture
def pay(monkeypatch):
    """Fake ShreePay. `state["paid"]` / `state["amount"]` control the verify answer."""
    state = {"paid": True, "amount": None, "orders": {}, "requests": [], "down": False}

    def handler(req):
        state["requests"].append(req)
        if state["down"]:
            raise httpx.ConnectError("down")
        body = json.loads(req.content)
        oid = body["orderId"]
        if req.url.path.endswith("/create"):
            state["orders"][oid] = int(body["amount"].replace(".", ""))
        amount = state["amount"] if state["amount"] is not None and req.url.path.endswith("/verify") else state["orders"][oid]
        verified = state["paid"] and req.url.path.endswith("/verify")
        return httpx.Response(200, json={"success": True, "data": {
            "orderId": oid, "amountPaise": amount, "status": "VERIFIED" if verified else "PENDING",
            "verified": verified, "paymentUrl": f"https://pay.example/{oid}"}})

    monkeypatch.setattr(shreepay, "make_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://shreepay.test",
        headers={"authorization": "Bearer test-key"}))
    return state


async def wallet(db, user_id):
    return await ledger.balance(db, "wallet", user_id)


async def new_order(browser, amount=50_000):
    r = await browser.send_json("POST", "/api/orders", json={"amount_paise": amount})
    assert r.status_code == 201, r.text
    return r.json()["order_id"]


async def test_credited_exactly_once_under_concurrency(browser, db, pay):
    user = await browser.register("asha")
    oid = await new_order(browser, 50_050)
    sent = json.loads(pay["requests"][0].content)
    assert sent == {"orderId": oid, "amount": "500.50"}
    pk = await db.scalar(select(Order.id))
    from app.db import SessionLocal

    async def check():
        async with SessionLocal() as s:
            return (await payments.check_order(s, pk)).status
    assert set(await asyncio.gather(*[check() for _ in range(8)])) == {"paid"}
    await browser.send_json("POST", f"/api/orders/{oid}/check")
    assert await wallet(db, user["id"]) == 50_050
    assert await db.scalar(select(func.count()).select_from(LedgerTxn)) == 1
    assert await db.scalar(select(func.sum(LedgerEntry.amount))) == 0


@pytest.mark.parametrize("change,status", [({"amount": 100}, "review"), ({"paid": False}, "pending"),
                                           ({"down": True}, "pending")])
async def test_no_credit_unless_verified_and_amount_matches(browser, db, pay, change, status):
    user = await browser.register("asha")
    oid = await new_order(browser)
    pay.update(change)
    r = await browser.send_json("POST", f"/api/orders/{oid}/check")
    assert r.json()["status"] == status and await wallet(db, user["id"]) == 0


async def test_poller_credits_and_expires(browser, db, pay):
    user = await browser.register("asha")
    await new_order(browser)
    pay["paid"] = False
    order = await db.scalar(select(Order))
    order.created_at = now() - timedelta(hours=26)
    await db.commit()
    await new_order(browser, 2_000)
    pay["paid"] = False
    await payments.poll_once()
    statuses = sorted((await db.scalars(select(Order.status))).all())
    assert statuses == ["expired", "pending"]
    pay["paid"] = True
    order = await db.scalar(select(Order).where(Order.status == "pending"))
    order.last_checked_at = None
    await db.commit()
    await payments.poll_once()
    assert await wallet(db, user["id"]) == 2_000


async def test_cannot_check_someone_elses_order(browser, db, pay):
    from tests.conftest import Browser
    await browser.register("asha")
    oid = await new_order(browser)
    async with Browser("203.0.113.99") as other:
        await other.register("mallory")
        assert (await other.send_json("POST", f"/api/orders/{oid}/check")).status_code == 404


async def test_purchase_splits_commission_and_is_idempotent(browser, db, pay):
    f = await make_api(db, price=9_999)
    f["sub"].status = "ended"
    await db.commit()
    user = await browser.register("asha")
    body = {"plan_id": f["plan"].id, "request_id": "req-00000001"}
    assert (await browser.send_json("POST", "/api/subscriptions", json=body)).status_code == 402
    oid = await new_order(browser, 20_000)
    await browser.send_json("POST", f"/api/orders/{oid}/check")
    for _ in range(2):
        r = await browser.send_json("POST", "/api/subscriptions", json=body)
        assert r.status_code == 200, r.text
    assert await wallet(db, user["id"]) == 10_001
    assert await ledger.balance(db, "earnings", f["provider"].id) == 9_999 - 1_499  # 15%
    assert await ledger.balance(db, "revenue") == 1_499
    assert await db.scalar(select(func.sum(Account.balance))) == 0


async def test_free_plan_quota_survives_resubscribe(browser, db, pay):
    f = await make_api(db)
    f["sub"].status = "ended"
    await db.commit()
    await browser.register("asha")
    body = {"plan_id": f["plan"].id, "request_id": "req-00000001"}
    await browser.send_json("POST", "/api/subscriptions", json=body)
    sub = await db.scalar(select(Subscription).where(Subscription.status == "active"))
    sub.used = 90
    await db.commit()
    await browser.send_json("DELETE", f"/api/subscriptions/{sub.id}")
    await browser.send_json("POST", "/api/subscriptions", json={**body, "request_id": "req-00000002"})
    assert await db.scalar(select(Subscription.used).where(Subscription.status == "active")) == 90
