import httpx
import pytest
from sqlalchemy import func, select, update

from app.models import Api, LedgerEntry, Subscription, User, Withdrawal, now
from app.services import domains, ledger, openapi, policy, ssrf
from tests.conftest import Browser
from tests.factory import make_api

FORM = {"name": "Quote service", "slug": "quote-service", "category": "Data", "summary": "Returns one quote per call",
        "base_url": "https://api.provider-host.com/v1", "secret_headers": {"X-Secret": "s3cret-value"},
        "endpoints": [{"method": "GET", "path": "/quote/{id}"}]}
PLANS = {"plans": [{"name": "Free", "price_paise": 0, "monthly_quota": 100, "rate_per_min": 10}]}


@pytest.fixture
def net(monkeypatch):
    async def resolve(host):
        return ["93.184.216.34"]
    monkeypatch.setattr(ssrf, "resolve", resolve)
    monkeypatch.setattr(ssrf, "make_transport", lambda: httpx.MockTransport(
        lambda r: httpx.Response(200, headers={"content-type": "application/json"},
                                 stream=httpx.ByteStream(b'{"from":"api.provider-host.com"}'))))
    records = []

    async def txt(name):
        return records
    monkeypatch.setattr(domains, "dns_txt", txt)
    return records


async def make_admin(browser, db):
    user = await browser.register("boss")
    await db.execute(update(User).where(User.id == user["id"]).values(is_admin=True))
    await db.commit()


async def test_publish_flow_needs_verification_test_plan_and_review(browser, db, net):
    await browser.register("maker")
    r = await browser.send_json("POST", "/api/provider/apis", json=FORM)
    assert r.status_code == 201, r.text
    api = r.json()
    base = f"/api/provider/apis/{api['id']}"
    call = {"method": "GET", "path": "/quote/1"}
    assert (await browser.send_json("POST", f"{base}/test", json=call)).status_code == 409
    assert (await browser.send_json("POST", f"{base}/verify", json={"method": "dns"})).status_code == 400
    net.append(api["verification"]["value"])
    assert (await browser.send_json("POST", f"{base}/verify", json={"method": "dns"})).json()["verified"]
    assert (await browser.send_json("POST", f"{base}/submit")).status_code == 409
    r = await browser.send_json("POST", f"{base}/test", json=call)
    assert r.json()["ok"] and "provider-host" not in r.json()["body"]
    await browser.send_json("PUT", f"{base}/plans", json=PLANS)
    assert (await browser.send_json("POST", f"{base}/submit")).json()["status"] == "pending"
    public = "/api/apis/maker/quote-service"
    assert (await browser.get(public)).status_code == 404
    async with Browser("203.0.113.50") as boss:
        await make_admin(boss, db)
        r = await boss.send_json("POST", f"/api/admin/apis/{api['id']}/approve", json={"revision": 1})
        assert r.status_code == 200, r.text
        assert (await boss.get("/api/admin/audit")).json()[0]["action"] == "api.approve"
    r = await browser.get(public)
    assert r.status_code == 200
    assert "provider-host" not in r.text and "s3cret" not in r.text
    # moving the API to a new host takes it offline, unverifies it and drops the old secrets
    moved = {**FORM, "base_url": "https://elsewhere.example.org", "secret_headers": None}
    r = (await browser.send_json("PUT", base, json=moved)).json()
    assert r["status"] == "draft" and not r["verified"] and r["secret_header_names"] == []


async def test_private_base_url_rejected_and_owner_isolation(browser, db, monkeypatch):
    async def resolve(host):
        return ["10.0.0.8"]
    monkeypatch.setattr(ssrf, "resolve", resolve)
    await browser.register("maker")
    r = await browser.send_json("POST", "/api/provider/apis", json=FORM)
    assert r.status_code == 422 and "private" in r.json()["detail"]
    f = await make_api(db, provider_name="other", buyer_name="someone")
    assert (await browser.send_json("POST", f"/api/provider/apis/{f['api'].id}/submit")).status_code == 404
    assert (await browser.get("/api/admin/users")).status_code == 403


async def test_withdrawal_hold_and_refund(browser, db):
    f = await make_api(db, price=100_000)
    buyer, maker = f["buyer"].id, f["provider"].id
    txn = await ledger.post(db, "seed", "topup", "seed", [("cash", 0, -200_000), ("wallet", buyer, 200_000)])
    txn = await ledger.post(db, "buy", "purchase", "buy", [
        ("wallet", buyer, -100_000), ("earnings", maker, 85_000), ("revenue", 0, 15_000)])
    f["sub"].ledger_txn_id = txn
    await db.commit()
    await make_admin(browser, db)
    r = await browser.send_json("POST", f"/api/admin/subscriptions/{f['sub'].id}/refund", json={"note": "outage"})
    assert r.status_code == 200, r.text
    assert (await browser.send_json("POST", f"/api/admin/subscriptions/{f['sub'].id}/refund", json={})).status_code == 409
    assert await ledger.balance(db, "wallet", buyer) == 200_000
    assert await ledger.balance(db, "earnings", maker) == 0 and await ledger.balance(db, "revenue") == 0

    await ledger.post(db, "seed2", "purchase", "x", [("cash", 0, -60_000), ("earnings", maker, 60_000)])
    w = Withdrawal(user_id=maker, amount_paise=60_000, upi_id="maker@upi", payable_at=now().replace(year=now().year + 1))
    db.add(w)
    await db.flush()
    await ledger.post(db, f"withdraw:{w.id}", "withdrawal", "w", [("earnings", maker, -60_000), ("payout", 0, 60_000)])
    await db.commit()
    url = f"/api/admin/withdrawals/{w.id}/paid"
    assert (await browser.send_json("POST", url, json={"utr": "UTR123456"})).status_code == 409  # still held
    w.payable_at = now()
    await db.commit()
    assert (await browser.send_json("POST", url, json={"utr": "UTR123456"})).status_code == 200
    assert (await browser.send_json("POST", url, json={"utr": "UTR123456"})).status_code == 409
    assert await ledger.balance(db, "payout") == 0
    assert await db.scalar(select(func.sum(LedgerEntry.amount))) == 0


def test_policy_screen():
    assert policy.screen("Aadhaar verification lookup")
    assert policy.screen("Get vehicle owner details")
    assert policy.screen("SMS bomber api") and policy.screen("torrent search")
    assert not policy.screen("Weather forecast by city", "Currency exchange rates")


def test_openapi_import_and_yaml_bomb():
    spec = """
openapi: 3.0.0
info: {title: Pets}
servers: [{url: "https://pets.example.com/v1"}]
paths:
  /pets/{id}:
    get:
      summary: One pet
      parameters: [{name: id, in: path, required: true, schema: {type: integer}}]
      responses:
        "200": {content: {application/json: {example: {id: 1}}}}
        "404": {description: Not found}
"""
    out = openapi.parse(spec)
    assert out["base_url"].endswith("/v1") and out["endpoints"][0]["errors"][0]["status"] == 404
    with pytest.raises(ValueError):
        openapi.parse("a: &a [x,x]\nb: [*a,*a]\npaths: {}")
