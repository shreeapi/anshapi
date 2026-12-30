import asyncio
import ipaddress
import logging
import re
import time
from datetime import timedelta
from urllib.parse import quote

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Api, RequestLog, Subscription, User, now
from ..security import decrypt
from . import ratelimit, ssrf
from .rewrite import Leak, Rewriter

log = logging.getLogger("anshapi.gateway")
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
FORWARD = ("accept", "accept-language", "content-type")


class GatewayError(Exception):
    def __init__(self, status: int, code: str, message: str, retry_after: int | None = None):
        self.status, self.code, self.message, self.retry_after = status, code, message, retry_after

    def payload(self) -> dict:
        return {"error": {"code": self.code, "message": self.message}}

    def headers(self) -> dict:
        return {"Retry-After": str(self.retry_after)} if self.retry_after else {}


def ip_allowed(ip: str, allowlist: list[str]) -> bool:
    if not allowlist:
        return True
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in ipaddress.ip_network(n, strict=False) for n in allowlist)


def match_path(template: str, path: str) -> str | None:
    """Return the safely encoded upstream path if `path` fits the declared template."""
    want, got = template.strip("/").split("/"), path.strip("/").split("/")
    if len(want) != len(got):
        return None
    out = []
    for w, g in zip(want, got):
        if g in (".", "..") or "\\" in g or "/" in g or any(ord(c) < 32 for c in g):
            return None
        if w.startswith("{") and w.endswith("}"):
            if not g:
                return None
        elif w != g:
            return None
        out.append(quote(g, safe="-._~!$&'()*+,;=:@"))
    return "/" + "/".join(out)


def find_endpoint(api: Api, method: str, path: str):
    # Literal segments win over parameters: /users/me before /users/{id}
    for ep in sorted(api.endpoints, key=lambda e: e.path.count("{")):
        if ep.method == method and (upstream := match_path(ep.path, path)) is not None:
            return ep, upstream
    return None, None


async def find_api(db: AsyncSession, provider: str, slug: str) -> Api | None:
    return await db.scalar(select(Api).join(User, User.id == Api.owner_id)
                           .where(User.username == provider, User.suspended.is_(False), Api.slug == slug,
                                  Api.status == "approved"))


async def consume_quota(db: AsyncSession, user_id: int, api_id: int) -> Subscription:
    sub = await db.scalar(select(Subscription).where(Subscription.user_id == user_id, Subscription.api_id == api_id,
                                                     Subscription.status == "active"))
    if not sub:
        raise GatewayError(403, "not_subscribed", "Subscribe to a plan for this API first.")
    period_end = sub.period_end  # read before any write can expire the loaded row
    if period_end <= now():
        if sub.price_paise:
            raise GatewayError(403, "subscription_expired", "Your subscription period has ended. Renew it to continue.")
        # Free plans roll over; the guard on period_end stops concurrent double resets.
        await db.execute(update(Subscription).where(Subscription.id == sub.id, Subscription.period_end <= now())
                         .values(used=0, period_end=now() + timedelta(days=30)))
        period_end = now() + timedelta(days=30)
    result = await db.execute(update(Subscription)
                              .where(Subscription.id == sub.id, Subscription.status == "active",
                                     Subscription.used < Subscription.quota)
                              .values(used=Subscription.used + 1).returning(Subscription.used))
    if result.first() is None:
        await db.commit()  # not rollback: that would expire objects the caller still reads
        wait = max(int((period_end - now()).total_seconds()), 1)
        raise GatewayError(429, "quota_exceeded", "Monthly quota used up.", wait)
    await db.commit()
    return sub


async def refund_quota(db: AsyncSession, sub_id: int) -> None:
    await db.execute(update(Subscription).where(Subscription.id == sub_id, Subscription.used > 0)
                     .values(used=Subscription.used - 1))


async def call(db: AsyncSession, *, user_id: int, key_id: str, api: Api, provider: str, method: str, path: str,
               query: str, headers, body: bytes) -> tuple[int, dict, bytes]:
    s = get_settings()
    endpoint, upstream_path = find_endpoint(api, method, path)
    if not endpoint:
        raise GatewayError(404, "unknown_endpoint", "This API has no such endpoint.")
    if len(body) > s.max_request_bytes:
        raise GatewayError(413, "request_too_large", "Request body is too large.")
    sub_row = (await db.execute(select(Subscription.rate_per_min, Subscription.used, Subscription.quota,
                                       Subscription.period_end, Subscription.price_paise).where(
        Subscription.user_id == user_id, Subscription.api_id == api.id, Subscription.status == "active"))).first()
    limits = {f"key:{key_id}": sub_row.rate_per_min * 10 if sub_row else 60, f"user:{user_id}": s.user_rate_per_min}
    if sub_row:
        limits[f"plan:{user_id}:{api.id}"] = sub_row.rate_per_min
        expired = sub_row.period_end <= now()
        if (not expired and sub_row.used < sub_row.quota) or (expired and not sub_row.price_paise):
            limits[f"api:{api.id}"] = s.api_rate_per_min
    if wait := await ratelimit.take(limits):
        raise GatewayError(429, "rate_limited", "Too many requests.", wait)

    sub = await consume_quota(db, user_id, api.id)
    sub_id = sub.id
    secret_headers = decrypt(api.secret_headers, {})
    send = {h: headers[h] for h in FORWARD if h in headers}
    send["user-agent"] = "AnshAPI-Gateway/1.0"
    send.update({k.lower(): v for k, v in secret_headers.items()})
    base = api.base_url.rstrip("/")
    url = base + upstream_path + (f"?{query}" if query else "")
    public = f"{s.public_url.rstrip('/')}/gateway/{provider}/{api.slug}"
    started = time.monotonic()
    status, out_headers, content, charged = 502, {}, b"", False
    failure = GatewayError(502, "upstream_error", "The API did not respond correctly. You were not charged.")
    try:
        try:
            result = await ssrf.fetch(method, url, send, body)
        except (ssrf.Blocked, ssrf.UpstreamError) as e:
            log.warning("upstream failure api=%s: %s", api.id, e)
        else:
            if result.status >= 500:
                pass
            elif result.status >= 400:
                status, charged, failure = result.status, True, None
                out_headers = {"content-type": "application/json"}
                content = (b'{"error":{"code":"upstream_rejected","message":'
                           b'"The API rejected this request. Check the path and parameters."}}')
            else:
                rw = Rewriter(api.base_url, public, list(secret_headers.values()), result.ips)
                try:
                    content, ctype = await asyncio.to_thread(
                        rw.body, result.content, result.headers.get("content-type", "application/octet-stream"))
                    status, out_headers, charged, failure = result.status, rw.headers(result.headers), True, None
                    out_headers["content-type"] = ctype
                except Leak:
                    log.warning("blocked leaking response api=%s", api.id)
    finally:
        if not charged:
            await refund_quota(db, sub_id)
        db.add(RequestLog(user_id=user_id, api_id=api.id, method=method, path=endpoint.path, status=status,
                          latency_ms=int((time.monotonic() - started) * 1000), charged=charged))
        await db.commit()
    if failure:
        raise failure
    return status, out_headers, content
