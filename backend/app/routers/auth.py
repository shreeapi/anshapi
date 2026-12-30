import hmac
import re
import secrets

import pyotp
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_db, redis
from ..deps import (CSRF_COOKIE, SESSION_COOKIE, check_csrf, client_ip, current_session, current_user, hit,
                    new_csrf, optional_session, start_session)
from ..models import LoginSession, User, now
from ..security import check_password, decrypt, encrypt, hash_password, sign, token
from ..services import avatars, mail, turnstile

router = APIRouter(prefix="/api/auth", tags=["auth"])

USERNAME = re.compile(r"^[a-z][a-z0-9_-]{2,29}$")
RESERVED = {"admin", "anshapi", "api", "gateway", "support", "root", "www", "status", "docs", "help", "billing"}
LOCK_AFTER, LOCK_SECONDS, OTP_TTL = 5, 900, 600


def check_password_rules(password: str, username: str) -> None:
    if not 10 <= len(password) <= 128:
        raise HTTPException(422, "Password must be 10 to 128 characters.")
    if username and username in password.lower():
        raise HTTPException(422, "Password must not contain your username.")
    if len(set(password)) < 5:
        raise HTTPException(422, "Password is too repetitive.")


def public_user(u: User) -> dict:
    return {"id": u.id, "username": u.username, "email": u.email, "avatar": u.avatar, "bio": u.bio,
            "is_admin": u.is_admin, "totp_enabled": u.totp_enabled, "email_verified": u.email_verified}


async def send_otp(email: str, purpose: str) -> None:
    if not await redis.set(f"otp:cool:{purpose}:{email}", 1, ex=60, nx=True):
        return
    await hit(f"otp:hour:{email}", 6, 3600)
    code = f"{secrets.randbelow(1_000_000):06d}"
    key = f"otp:{purpose}:{email}"
    await redis.delete(key)
    await redis.hset(key, mapping={"hash": sign(f"{purpose}|{email}|{code}"), "tries": 0})
    await redis.expire(key, OTP_TTL)
    await mail.send(email, "Your AnshAPI code", f"Your code is {code}. It expires in 10 minutes.")


async def consume_otp(email: str, purpose: str, code: str) -> None:
    key = f"otp:{purpose}:{email}"
    stored = await redis.hget(key, "hash")
    if not stored:
        raise HTTPException(400, "Code expired. Request a new one.")
    if await redis.hincrby(key, "tries", 1) > 5:
        await redis.delete(key)
        raise HTTPException(400, "Too many wrong codes. Request a new one.")
    if not hmac.compare_digest(stored, sign(f"{purpose}|{email}|{code.strip()}")):
        raise HTTPException(400, "Wrong code.")
    if not await redis.delete(key):  # single use
        raise HTTPException(400, "Code already used.")


@router.get("/csrf")
async def csrf(request: Request, response: Response):
    value = new_csrf(response, request.cookies.get(SESSION_COOKIE, ""))
    return {"csrf": value, "turnstile_site_key": get_settings().turnstile_site_key}


@router.get("/me")
async def me(s: LoginSession | None = Depends(optional_session)):
    return {"user": public_user(s.user) if s else None}


@router.post("/signup", status_code=201)
async def signup(request: Request, username: str = Form(), email: str = Form(max_length=254),
                 password: str = Form(), captcha: str = Form(""), avatar: UploadFile = File(),
                 db: AsyncSession = Depends(get_db)):
    check_csrf(request)
    ip = client_ip(request)
    await hit(f"signup:{ip}", 5, 3600)
    await turnstile.verify(captcha, ip)
    username, email = username.strip().lower(), email.strip().lower()
    if not USERNAME.match(username) or username in RESERVED:
        raise HTTPException(422, "Username: 3-30 letters, digits, _ or -, starting with a letter.")
    local, _, domain = email.rpartition("@")
    if not re.match(r"^[a-z0-9.+_-]+$", local) or domain not in get_settings().email_domains:
        raise HTTPException(422, f"Use a {', '.join(sorted(get_settings().email_domains))} address.")
    check_password_rules(password, username)

    # An unverified signup older than the code lifetime does not reserve a name forever.
    stale = await db.scalars(select(User).where(or_(User.username == username, User.email == email)))
    for u in stale:
        if u.email_verified or (now() - u.created_at).total_seconds() < OTP_TTL:
            raise HTTPException(409, "That username or email is already registered.")
        await db.delete(u)
    await db.flush()
    user = User(username=username, email=email, password_hash=await hash_password(password),
                avatar=await avatars.save(avatar))
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        raise HTTPException(409, "That username or email is already registered.")
    await send_otp(email, "verify")
    return {"email": email}


class EmailBody(BaseModel):
    email: str = Field(max_length=254)
    captcha: str = ""


class CodeBody(EmailBody):
    code: str = Field(max_length=10)


@router.post("/verify-email", dependencies=[Depends(check_csrf)])
async def verify_email(body: CodeBody, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    await hit(f"verify:{client_ip(request)}", 20, 900)
    email = body.email.strip().lower()
    await consume_otp(email, "verify", body.code)
    user = await db.scalar(select(User).where(User.email == email))
    if not user or user.suspended:
        raise HTTPException(400, "Account unavailable.")
    user.email_verified = True
    await start_session(db, request, response, user)
    return {"user": public_user(user)}


@router.post("/resend", dependencies=[Depends(check_csrf)])
async def resend(body: EmailBody, request: Request, db: AsyncSession = Depends(get_db)):
    await hit(f"resend:{client_ip(request)}", 5, 900)
    email = body.email.strip().lower()
    user = await db.scalar(select(User).where(User.email == email))
    if user and not user.email_verified:
        await send_otp(email, "verify")
    return {"ok": True}


class LoginBody(BaseModel):
    login: str = Field(max_length=254)
    password: str = Field(max_length=128)
    totp: str = Field("", max_length=10)
    captcha: str = ""


async def check_totp(user: User, code: str) -> bool:
    if not re.fullmatch(r"\d{6}", code):
        return False
    if not pyotp.TOTP(decrypt(user.totp_secret)).verify(code, valid_window=1):
        return False
    return bool(await redis.set(f"totp:used:{user.id}:{code}", 1, ex=120, nx=True))  # no replay


@router.post("/login", dependencies=[Depends(check_csrf)])
async def login(body: LoginBody, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    ip, ident = client_ip(request), body.login.strip().lower()
    await hit(f"login:ip:{ip}", 30, 900)
    user = await db.scalar(select(User).where(or_(User.username == ident, User.email == ident)))
    lock = f"login:fail:{user.id if user else ident}"
    # Count the attempt before checking it, so parallel guesses cannot slip past the limit.
    attempts = await redis.incr(lock)
    if attempts <= LOCK_AFTER:
        await redis.expire(lock, LOCK_SECONDS)
    else:
        raise HTTPException(429, "Account locked for 15 minutes after repeated failures.",
                            headers={"Retry-After": str(max(await redis.ttl(lock), 1))})
    step = f"totp:step:{user.id}:{ip}" if user else None
    # The second step of 2FA needs no new captcha, but only if this IP just passed the password.
    if not (body.totp and step and await redis.get(step)):
        try:
            await turnstile.verify(body.captcha, ip)
        except HTTPException:
            await redis.decr(lock)
            raise

    if not await check_password(user.password_hash if user else None, body.password):
        raise HTTPException(401, "Wrong username, email or password.")
    if user.suspended:
        raise HTTPException(403, "This account is suspended.")
    if not user.email_verified:
        await redis.delete(lock)
        await send_otp(user.email, "verify")
        return {"verify_email": user.email}
    if user.totp_enabled:
        if not body.totp:
            await hit(f"totp:start:{ident}:{ip}", 10, 900)
            await redis.decr(lock)
            await redis.set(step, 1, ex=300)
            return {"totp_required": True}
        if not await check_totp(user, body.totp):
            raise HTTPException(401, "Wrong authentication code.")
    await redis.delete(lock)
    await start_session(db, request, response, user)
    return {"user": public_user(user)}


@router.post("/forgot", dependencies=[Depends(check_csrf)])
async def forgot(body: EmailBody, request: Request, db: AsyncSession = Depends(get_db)):
    ip = client_ip(request)
    await hit(f"forgot:{ip}", 5, 900)
    await turnstile.verify(body.captcha, ip)
    email = body.email.strip().lower()
    if await db.scalar(select(User.id).where(User.email == email)):
        await send_otp(email, "reset")
    return {"ok": True}  # same answer whether or not the account exists


class ResetBody(CodeBody):
    password: str = Field(max_length=128)


@router.post("/reset", dependencies=[Depends(check_csrf)])
async def reset(body: ResetBody, request: Request, db: AsyncSession = Depends(get_db)):
    await hit(f"reset:{client_ip(request)}", 20, 900)
    email = body.email.strip().lower()
    user = await db.scalar(select(User).where(User.email == email))
    check_password_rules(body.password, user.username if user else "")
    await consume_otp(email, "reset", body.code)
    if not user:
        raise HTTPException(400, "Account unavailable.")
    user.password_hash = await hash_password(body.password)
    user.email_verified = True
    await db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    await db.commit()
    await redis.delete(f"login:fail:{user.id}")
    return {"ok": True}


@router.post("/logout")
async def logout(response: Response, s: LoginSession = Depends(current_session), db: AsyncSession = Depends(get_db)):
    await db.execute(delete(LoginSession).where(LoginSession.id == s.id))
    await db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/", secure=True)
    response.delete_cookie(CSRF_COOKIE, path="/", secure=True)
    return {"ok": True}


@router.get("/sessions")
async def sessions(s: LoginSession = Depends(current_session), db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(select(LoginSession).where(LoginSession.user_id == s.user_id, LoginSession.expires_at > now())
                            .order_by(LoginSession.last_seen.desc()))
    return [{"id": r.id, "ip": r.ip, "user_agent": r.user_agent, "last_seen": r.last_seen,
             "created_at": r.created_at, "current": r.id == s.id} for r in rows]


@router.delete("/sessions/{session_id}")
async def revoke_session(session_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    r = await db.execute(delete(LoginSession).where(LoginSession.id == session_id, LoginSession.user_id == user.id))
    if not r.rowcount:
        raise HTTPException(404, "Session not found.")
    await db.commit()
    return {"ok": True}


@router.post("/2fa/setup")
async def totp_setup(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    u = await db.get(User, user.id)
    if u.totp_enabled:
        raise HTTPException(409, "Two-factor sign-in is already on.")
    secret = pyotp.random_base32()
    u.totp_secret = encrypt(secret)
    await db.commit()
    return {"secret": secret, "uri": pyotp.TOTP(secret).provisioning_uri(u.email, issuer_name="AnshAPI")}


class TotpBody(BaseModel):
    code: str = Field(max_length=10)
    password: str = Field(max_length=128)


@router.post("/2fa/{action}")
async def totp_toggle(action: str, body: TotpBody, s: LoginSession = Depends(current_session),
                      db: AsyncSession = Depends(get_db)):
    if action not in ("enable", "disable"):
        raise HTTPException(404, "Not found.")
    await hit(f"2fa:{s.user_id}", 10, 900)
    u = await db.get(User, s.user_id)
    if not await check_password(u.password_hash, body.password) or not u.totp_secret or not await check_totp(u, body.code):
        raise HTTPException(400, "Password or code is wrong.")
    u.totp_enabled = action == "enable"
    if not u.totp_enabled:
        u.totp_secret = None
    await db.execute(delete(LoginSession).where(LoginSession.user_id == u.id, LoginSession.id != s.id))
    await db.commit()
    return {"totp_enabled": u.totp_enabled}
