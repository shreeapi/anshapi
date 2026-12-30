import asyncio
import json

import httpx
import pytest
from sqlalchemy import select

from app.models import RequestLog, Subscription
from app.services import ssrf
from tests.conftest import Browser
from tests.factory import make_api

URL = "/gateway/maker/quotes"


@pytest.fixture
def upstream(monkeypatch):
    state = {"requests": [], "response": lambda r: (200, {"content-type": "application/json"}, b'{"ok":true}')}

    async def resolve(host):
        return ["93.184.216.34"]

    def handler(req):
        state["requests"].append(req)
        status, headers, body = state["response"](req)
        return httpx.Response(status, headers=headers, stream=httpx.ByteStream(body))

    monkeypatch.setattr(ssrf, "resolve", resolve)
    monkeypatch.setattr(ssrf, "make_transport", lambda: httpx.MockTransport(handler))
    return state


async def used(db, sub_id):
    return await db.scalar(select(Subscription.used).where(Subscription.id == sub_id))


async def test_proxies_with_secrets_and_never_reveals_domain(browser, db, upstream):
    f = await make_api(db)
    body = {"self": "https://api.secretcorp.com/v2/quote/1", "cdn": "https://CDN.SecretCorp.com/a.png",
            "esc": "https:\\/\\/api.secretcorp.com/v2", "enc": "https%3A%2F%2Fapi.secretcorp.com%2Fv2",
            "mail": "help@secretcorp.com", "ip": "served by 93.184.216.34",
            "echo": "Bearer super-secret-upstream", "bare": "super-secret-upstream", "secretcorp.com": 1}
    upstream["response"] = lambda r: (200, {
        "content-type": "application/json", "server": "nginx/secretcorp", "x-powered-by": "php",
        "set-cookie": "a=1; Domain=secretcorp.com", "content-disposition": "inline; filename=secretcorp.com.json",
    }, json.dumps(body).encode())
    r = await browser.get(f"{URL}/quote/1?lang=en", headers={"x-api-key": f["key"], "cookie": "c=1"})
    assert r.status_code == 200, r.text
    dump = (r.text + str(r.headers)).lower()
    assert "secretcorp" not in dump and "93.184" not in dump and "super-secret" not in dump
    assert r.json()["self"] == "https://anshapi.tech/gateway/maker/quotes/quote/1"
    assert not {"server", "x-powered-by", "set-cookie"} & set(r.headers)
    sent = upstream["requests"][0]
    assert sent.headers["authorization"] == "Bearer super-secret-upstream" and sent.url.path == "/v2/quote/1"
    assert "x-api-key" not in sent.headers and "cookie" not in sent.headers and "x-real-ip" not in sent.headers
    assert await used(db, f["sub"].id) == 1


@pytest.mark.parametrize("status", [500, 503])
async def test_upstream_5xx_is_generic_and_free(browser, db, upstream, status):
    f = await make_api(db)
    upstream["response"] = lambda r: (status, {"content-type": "text/html"}, b"<h1>api.secretcorp.com crashed</h1>")
    r = await browser.get(f"{URL}/random", headers={"x-api-key": f["key"]})
    assert r.status_code == 502 and "secretcorp" not in r.text
    assert await used(db, f["sub"].id) == 0
    assert (await db.scalar(select(RequestLog))).charged is False


async def test_connection_failure_is_free_and_4xx_is_scrubbed(browser, db, upstream):
    f = await make_api(db)
    def boom(req):
        raise httpx.ConnectError("could not reach api.secretcorp.com")
    upstream["response"] = boom
    r = await browser.get(f"{URL}/random", headers={"x-api-key": f["key"]})
    assert r.status_code == 502 and "secretcorp" not in r.text and await used(db, f["sub"].id) == 0
    upstream["response"] = lambda r: (422, {}, b"bad input at api.secretcorp.com")
    r = await browser.get(f"{URL}/random", headers={"x-api-key": f["key"]})
    assert r.status_code == 422 and "secretcorp" not in r.text and await used(db, f["sub"].id) == 1


async def test_binary_response_containing_domain_is_blocked(browser, db, upstream):
    f = await make_api(db)
    upstream["response"] = lambda r: (200, {"content-type": "image/png"}, b"\x89PNG..secretcorp.com..")
    r = await browser.get(f"{URL}/random", headers={"x-api-key": f["key"]})
    assert r.status_code == 502 and await used(db, f["sub"].id) == 0


async def test_keys_paths_and_allowlist(browser, db, upstream):
    f = await make_api(db)
    h = {"x-api-key": f["key"]}
    assert (await browser.get(f"{URL}/random")).status_code == 401
    assert (await browser.get(f"{URL}/random", headers={"x-api-key": "ansh_nope"})).status_code == 401
    for path in ("admin", "quote/..%2F..%2Fadmin", "quote/%2e%2e", "quote/1/extra"):
        assert (await browser.get(f"{URL}/{path}", headers=h)).status_code in (400, 404), path
    assert upstream["requests"] == []
    f["key_row"].ip_allowlist = ["198.51.100.0/24"]
    db.add(f["key_row"])
    await db.commit()
    assert (await browser.get(f"{URL}/random", headers=h)).status_code == 403
    assert (await browser.get(f"{URL}/random", headers={**h, "x-real-ip": "198.51.100.7"})).status_code == 200
