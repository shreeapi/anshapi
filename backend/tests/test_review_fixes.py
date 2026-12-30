import asyncio
import time
from datetime import timedelta

from sqlalchemy import select, update

from app.models import Api, Subscription, User, Withdrawal, now
from app.services import ledger
from app.services.rewrite import Rewriter
from tests.conftest import Browser
from tests.factory import make_api
from tests.test_gateway import URL, upstream  # noqa: F401
from tests.test_provider_admin import make_admin


async def sell(db, f, age_days=0):
    buyer, maker = f["buyer"].id, f["provider"].id
    await ledger.post(db, "seed", "topup", "seed", [("cash", 0, -100_000), ("wallet", buyer, 100_000)])
    f["sub"].ledger_txn_id = await ledger.post(db, "buy", "purchase", "buy", [
        ("wallet", buyer, -100_000), ("earnings", maker, 85_000), ("revenue", 0, 15_000)])
    f["sub"].created_at = now() - timedelta(days=age_days)
    await db.commit()


async def as_provider(browser, db, f):
    user = await browser.register("seller")
    await db.execute(update(Api).values(owner_id=user["id"]))
    await db.commit()
    f["provider"] = await db.get(User, user["id"])


async def test_new_sales_cannot_be_withdrawn_and_refund_cancels_held_payout(browser, db):
    f = await make_api(db, price=100_000)
    await as_provider(browser, db, f)
    await sell(db, f)
    body = {"amount_paise": 85_000, "upi_id": "maker@upi", "password": "correct-horse-battery"}
    assert (await browser.send_json("POST", "/api/me/withdrawals", json=body)).status_code == 402
    f["sub"].created_at = now() - timedelta(days=8)
    await db.commit()
    assert (await browser.send_json("POST", "/api/me/withdrawals", json=body)).status_code == 201
    async with Browser("203.0.113.60") as boss:
        await make_admin(boss, db)
        r = await boss.send_json("POST", f"/api/admin/subscriptions/{f['sub'].id}/refund", json={})
        assert r.status_code == 200, r.text
    assert await db.scalar(select(Withdrawal.status)) == "rejected"
    assert await ledger.balance(db, "earnings", f["provider"].id) == 0
    assert await ledger.balance(db, "payout") == 0


async def test_provider_cannot_pull_a_paid_api(browser, db):
    f = await make_api(db, price=100_000)
    await as_provider(browser, db, f)
    r = await browser.send_json("DELETE", f"/api/provider/apis/{f['api'].id}")
    assert r.status_code == 200 and "stays online" in r.json()["message"]
    assert await db.scalar(select(Api.status)) == "approved"


def test_rewriter_is_linear_and_hides_subdomains():
    rw = Rewriter("https://api.secretcorp.com", "https://anshapi.tech/gateway/a/b")
    started = time.monotonic()
    rw.text("A" * 2_000_000 + " a." * 100_000)
    assert time.monotonic() - started < 1
    assert rw.text("see x.y.SecretCorp.com now") == "see anshapi.tech now"
    assert rw.text(".secretcorp.com") == ".anshapi.tech"


async def test_non_subscribers_do_not_use_the_api_bucket(browser, db, upstream, monkeypatch):
    from app.config import get_settings
    from app.routers.account import make_key
    monkeypatch.setattr(get_settings(), "api_rate_per_min", 3)
    f = await make_api(db)
    outsider = User(username="outsider", email="o@gmail.com", password_hash="x", email_verified=True)
    db.add(outsider)
    await db.flush()
    key, raw = make_key(outsider.id, "k", [])
    db.add(key)
    await db.commit()
    for _ in range(10):
        assert (await browser.get(f"{URL}/random", headers={"x-api-key": raw})).status_code == 403
    assert (await browser.get(f"{URL}/random", headers={"x-api-key": f["key"]})).status_code == 200


async def test_parallel_password_guesses_stop_at_the_limit(browser):
    await browser.register("asha")
    async with Browser() as other:
        await other.get("/api/auth/csrf")
        results = await asyncio.gather(*[other.send_json(
            "POST", "/api/auth/login", json={"login": "asha", "password": f"wrong-{i}"}) for i in range(20)])
    assert sorted(r.status_code for r in results) == [401] * 5 + [429] * 15


async def test_public_text_is_scrubbed(browser, monkeypatch):
    from app.services import ssrf

    async def resolve(host):
        return ["93.184.216.34"]
    monkeypatch.setattr(ssrf, "resolve", resolve)
    await browser.register("maker")
    r = await browser.send_json("POST", "/api/provider/apis", json={
        "name": "Quote service", "slug": "quotes", "category": "Data", "summary": "Quotes from api.secretcorp.com",
        "docs": "See https://api.secretcorp.com/v1/help", "base_url": "https://api.secretcorp.com/v1",
        "endpoints": [{"method": "GET", "path": "/q", "sample_response": '{"u":"https://cdn.secretcorp.com/x"}'}]})
    body = r.json()
    public = str([body["summary"], body["docs"], body["endpoints"]])
    assert r.status_code == 201 and "secretcorp" not in public
    assert "gateway/maker/quotes/help" in body["docs"]


async def test_stale_approval_is_refused(browser, db):
    f = await make_api(db)
    await db.execute(update(Api).values(status="pending", revision=2))
    await db.commit()
    await make_admin(browser, db)
    url = f"/api/admin/apis/{f['api'].id}/approve"
    assert (await browser.send_json("POST", url, json={"revision": 1})).status_code == 409
    assert (await browser.send_json("POST", url, json={"revision": 2})).status_code == 200
