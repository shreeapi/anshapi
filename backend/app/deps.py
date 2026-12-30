import hmac
from datetime import timedelta

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .db import get_db, redis
from .models import AuditLog, LoginSession, User, now
from .security import sha256, sign, token

SESSION_COOKIE = "__Host-anshapi_session"
CSRF_COOKIE = "__Host-anshapi_csrf"


def client_ip(request: Request) -> str:
    # Nginx overwrites X-Real-IP, and the app port is bound to 127.0.0.1 only.
    if get_settings().trust_proxy and request.headers.get("x-real-ip"):
        return request.headers["x-real-ip"][:45]
    return request.client.host if request.client else "0.0.0.0"


async def hit(key: str, limit: int, window: int) -> None:
    """Fixed-window limiter for auth and form endpoints."""
    async with redis.pipeline(transaction=True) as p:
        p.set(key, 0, ex=window, nx=True)
        p.incr(key)
        p.ttl(key)
        _, count, ttl = await p.execute()
    if count > limit:
        raise HTTPException(429, "Too many attempts. Try again later.", headers={"Retry-After": str(max(ttl, 1))})


def new_csrf(response: Response, session_token: str = "") -> str:
    nonce = token(18)
    value = f"{nonce}.{sign(nonce + '|' + session_token)}"
    response.set_cookie(CSRF_COOKIE, value, secure=True, httponly=False, samesite="lax", path="/")
    return value


def check_csrf(request: Request) -> None:
    cookie = request.cookies.get(CSRF_COOKIE, "")
    header = request.headers.get("x-csrf-token", "")
    nonce, _, mac = cookie.partition(".")
    session_token = request.cookies.get(SESSION_COOKIE, "")
    valid = (cookie and hmac.compare_digest(cookie, header)
             and hmac.compare_digest(mac, sign(nonce + "|" + session_token)))
    origin = request.headers.get("origin")
    if origin and origin != get_settings().public_url.rstrip("/"):
        valid = False
    if not valid:
        raise HTTPException(403, "Security token missing or expired. Reload the page.")


async def start_session(db: AsyncSession, request: Request, response: Response, user: User) -> None:
    raw = token()
    days = get_settings().session_days
    db.add(LoginSession(user_id=user.id, token_hash=sha256(raw), ip=client_ip(request),
                        user_agent=request.headers.get("user-agent", "")[:300],
                        expires_at=now() + timedelta(days=days)))
    await db.commit()
    response.set_cookie(SESSION_COOKIE, raw, max_age=days * 86400, secure=True, httponly=True,
                        samesite="lax", path="/")
    new_csrf(response, raw)


async def optional_session(request: Request, db: AsyncSession = Depends(get_db)) -> LoginSession | None:
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw:
        return None
    s = await db.scalar(select(LoginSession).where(LoginSession.token_hash == sha256(raw)))
    if not s or s.expires_at < now() or s.user.suspended:
        return None
    if now() - s.last_seen > timedelta(minutes=5):
        s.last_seen = now()
        await db.commit()
    return s


async def current_session(request: Request, s: LoginSession | None = Depends(optional_session)) -> LoginSession:
    if not s:
        raise HTTPException(401, "Sign in to continue.")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        check_csrf(request)
    return s


async def current_user(s: LoginSession = Depends(current_session)) -> User:
    return s.user


async def admin_user(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(403, "Admin access required.")
    if get_settings().is_production and not user.totp_enabled:
        raise HTTPException(403, "Turn on two-factor sign-in (Security tab) to use the admin panel.")
    return user


def audit(db: AsyncSession, request: Request, admin: User, action: str, target: str, detail: str = "") -> None:
    db.add(AuditLog(admin_id=admin.id, action=action, target=target, detail=detail[:500], ip=client_ip(request)))
