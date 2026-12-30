import asyncio

from app.config import get_settings
from app.services import ratelimit
from tests.factory import make_api
from tests.test_gateway import URL, upstream, used  # noqa: F401  (fixture re-export)


async def test_plan_rate_limit_returns_retry_after(browser, db, upstream):
    f = await make_api(db, rate=3)
    h = {"x-api-key": f["key"]}
    codes = [(await browser.get(f"{URL}/random", headers=h)).status_code for _ in range(3)]
    r = await browser.get(f"{URL}/random", headers=h)
    assert codes == [200, 200, 200] and r.status_code == 429 and 1 <= int(r.headers["retry-after"]) <= 60
    assert await used(db, f["sub"].id) == 3  # rejected calls are not counted


async def test_ip_limit_applies_to_bad_keys(browser, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "ip_rate_per_min", 2)
    codes = [(await browser.get(f"{URL}/random", headers={"x-api-key": "guess"})).status_code for _ in range(3)]
    assert codes == [401, 401, 429]


async def test_limiter_is_all_or_nothing():
    assert await ratelimit.take({"a": 5, "b": 1}) == 0
    assert await ratelimit.take({"a": 5, "b": 1}) > 0
    for _ in range(4):
        assert await ratelimit.take({"a": 5}) == 0
    assert await ratelimit.take({"a": 5}) > 0


async def test_quota_is_atomic_under_concurrency(browser, db, upstream):
    f = await make_api(db, quota=10)
    results = await asyncio.gather(*[browser.get(f"{URL}/random", headers={"x-api-key": f["key"]}) for _ in range(30)])
    codes = [r.status_code for r in results]
    assert codes.count(200) == 10 and codes.count(429) == 20
    assert await used(db, f["sub"].id) == 10
    assert int(next(r for r in results if r.status_code == 429).headers["retry-after"]) > 86400
