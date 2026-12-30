import ipaddress
from datetime import timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..deps import current_session, current_user, hit
from ..models import Account, ApiKey, LoginSession, Notification, RequestLog, Subscription, User, now
from ..security import check_password, hash_password, sha256, token
from ..services import avatars
from .auth import check_password_rules, public_user

router = APIRouter(prefix="/api/me", tags=["account"])
IST_DAY = func.date(func.timezone("Asia/Kolkata", RequestLog.created_at))


class KeyBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    ip_allowlist: list[str] = Field(default=[], max_length=20)


def clean_ips(items: list[str]) -> list[str]:
    try:
        return [str(ipaddress.ip_network(i.strip(), strict=False)) for i in items if i.strip()]
    except ValueError:
        raise HTTPException(422, "IP allowlist entries must be IP addresses or CIDR ranges.")


def key_view(k: ApiKey) -> dict:
    return {"id": k.id, "name": k.name, "prefix": k.prefix, "ip_allowlist": k.ip_allowlist,
            "created_at": k.created_at, "last_used_at": k.last_used_at, "revoked_at": k.revoked_at}


def make_key(user_id: int, name: str, ips: list[str]) -> tuple[ApiKey, str]:
    raw = "ansh_" + token(32)
    return ApiKey(user_id=user_id, name=name, prefix=raw[:12], key_hash=sha256(raw), ip_allowlist=ips), raw


async def own_key(db: AsyncSession, user: User, key_id: int) -> ApiKey:
    k = await db.scalar(select(ApiKey).where(ApiKey.id == key_id, ApiKey.user_id == user.id))
    if not k:
        raise HTTPException(404, "Key not found.")
    return k


@router.get("/keys")
async def keys(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    return [key_view(k) for k in await db.scalars(select(ApiKey).where(ApiKey.user_id == user.id).order_by(ApiKey.id.desc()))]


@router.post("/keys", status_code=201)
async def create_key(body: KeyBody, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    count = await db.scalar(select(func.count()).select_from(ApiKey).where(ApiKey.user_id == user.id, ApiKey.revoked_at.is_(None)))
    if count >= 10:
        raise HTTPException(409, "You can have at most 10 active keys.")
    key, raw = make_key(user.id, body.name, clean_ips(body.ip_allowlist))
    db.add(key)
    await db.commit()
    return {**key_view(key), "key": raw}  # the only time the key is ever returned


@router.post("/keys/{key_id}/rotate", status_code=201)
async def rotate(key_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    old = await own_key(db, user, key_id)
    if old.revoked_at:
        raise HTTPException(409, "Key is already revoked.")
    old.revoked_at = now()
    key, raw = make_key(user.id, old.name, old.ip_allowlist)
    db.add(key)
    await db.commit()
    return {**key_view(key), "key": raw}


@router.delete("/keys/{key_id}")
async def revoke(key_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    k = await own_key(db, user, key_id)
    k.revoked_at = k.revoked_at or now()
    await db.commit()
    return {"ok": True}


@router.get("/overview")
async def overview(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    balance = await db.scalar(select(Account.balance).where(Account.kind == "wallet", Account.user_id == user.id)) or 0
    today = func.date(func.timezone("Asia/Kolkata", func.now()))
    calls_today = await db.scalar(select(func.count()).select_from(RequestLog).where(RequestLog.user_id == user.id, IST_DAY == today))
    calls_month = await db.scalar(select(func.count()).select_from(RequestLog).where(
        RequestLog.user_id == user.id, func.date_trunc("month", IST_DAY) == func.date_trunc("month", today)))
    daily = await db.execute(select(IST_DAY, func.count(), func.count().filter(RequestLog.status >= 400))
                             .where(RequestLog.user_id == user.id, RequestLog.created_at > now() - timedelta(days=30))
                             .group_by(IST_DAY).order_by(IST_DAY))
    subs = await db.scalars(select(Subscription).where(Subscription.user_id == user.id, Subscription.status == "active"))
    return {"balance_paise": balance, "calls_today": calls_today, "calls_month": calls_month,
            "daily": [{"date": str(d), "calls": c, "errors": e} for d, c, e in daily],
            "subscriptions": [{"id": x.id, "api": x.api.name, "slug": x.api.slug, "provider": x.api.owner.username,
                               "plan": x.plan.name, "used": x.used, "quota": x.quota, "price_paise": x.price_paise,
                               "period_end": x.period_end} for x in subs]}


@router.get("/logs")
async def logs(page: int = 1, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(select(RequestLog).where(RequestLog.user_id == user.id).order_by(RequestLog.id.desc())
                            .limit(50).offset((max(page, 1) - 1) * 50))
    return [{"id": r.id, "api_id": r.api_id, "method": r.method, "path": r.path, "status": r.status,
             "latency_ms": r.latency_ms, "charged": r.charged, "created_at": r.created_at} for r in rows]


@router.get("/notifications")
async def notifications(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(select(Notification).where(Notification.user_id == user.id).order_by(Notification.id.desc()).limit(50))
    return [{"id": n.id, "message": n.message, "read": n.read, "created_at": n.created_at} for n in rows]


@router.post("/notifications/read")
async def mark_read(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await db.execute(update(Notification).where(Notification.user_id == user.id).values(read=True))
    await db.commit()
    return {"ok": True}


@router.post("/profile")
async def profile(bio: str = Form("", max_length=500), avatar: UploadFile | None = File(None),
                  user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    u = await db.get(User, user.id)
    u.bio = bio.strip()
    if avatar and avatar.filename:
        await hit(f"avatar:{u.id}", 10, 3600)
        u.avatar = await avatars.save(avatar)
    await db.commit()
    return {"user": public_user(u)}


class PasswordBody(BaseModel):
    current: str = Field(max_length=128)
    new: str = Field(max_length=128)


@router.post("/password")
async def password(body: PasswordBody, s: LoginSession = Depends(current_session), db: AsyncSession = Depends(get_db)):
    await hit(f"password:{s.user_id}", 5, 900)
    u = await db.get(User, s.user_id)
    if not await check_password(u.password_hash, body.current):
        raise HTTPException(400, "Current password is wrong.")
    check_password_rules(body.new, u.username)
    u.password_hash = await hash_password(body.new)
    await db.execute(delete(LoginSession).where(LoginSession.user_id == u.id, LoginSession.id != s.id))
    await db.commit()
    return {"ok": True}
