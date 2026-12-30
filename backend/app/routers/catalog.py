from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_db, redis
from ..deps import check_csrf, client_ip, current_user, hit, optional_session
from ..models import (Api, Changelog, LoginSession, Plan, Report, RequestLog, Review, Setting, Subscription,
                      User, now)
from ..services import turnstile
from ..services.catalog import CATEGORIES, health

router = APIRouter(prefix="/api", tags=["catalog"])

min_price = select(func.min(Plan.price_paise)).where(Plan.api_id == Api.id, Plan.active).scalar_subquery()
avg_rating = select(func.avg(Review.rating)).where(Review.api_id == Api.id).scalar_subquery()
review_count = select(func.count()).where(Review.api_id == Api.id).scalar_subquery()
week_calls = select(func.count()).where(RequestLog.api_id == Api.id,
                                        RequestLog.created_at > func.now() - timedelta(days=7)).scalar_subquery()


def listed():
    return (select(Api, min_price, avg_rating, review_count).join(User, User.id == Api.owner_id)
            .where(Api.status == "approved", User.suspended.is_(False)))


def card(row) -> dict:
    a, price, rating, count = row
    return {"slug": a.slug, "name": a.name, "summary": a.summary, "category": a.category,
            "provider": a.owner.username, "min_price_paise": price, "reviews": count,
            "rating": round(float(rating), 1) if rating else None, "approved_at": a.approved_at}


async def cards(db, query):
    return [card(r) for r in (await db.execute(query)).all()]


async def commission_bps(db: AsyncSession) -> int:
    row = await db.get(Setting, "commission_bps")
    return int(row.value) if row else get_settings().default_commission_bps


@router.get("/home")
async def home(db: AsyncSession = Depends(get_db)):
    counts = dict((await db.execute(select(Api.category, func.count()).join(User, User.id == Api.owner_id)
                                    .where(Api.status == "approved", User.suspended.is_(False))
                                    .group_by(Api.category))).all())
    s = get_settings()
    return {"categories": [{"name": c, "count": counts.get(c, 0)} for c in CATEGORIES],
            "trending": await cards(db, listed().where(week_calls > 0).order_by(week_calls.desc()).limit(6)),
            "newest": await cards(db, listed().order_by(Api.approved_at.desc()).limit(6)),
            "commission_bps": await commission_bps(db), "withdraw_min_paise": s.withdraw_min_paise}


@router.get("/apis")
async def search(q: str = "", category: str = "", max_price: int | None = None, min_rating: float | None = None,
                 sort: str = "trending", page: int = 1, db: AsyncSession = Depends(get_db)):
    query = listed()
    if q.strip():
        like = "%" + q.strip()[:60].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.where(or_(Api.name.ilike(like), Api.summary.ilike(like), Api.category.ilike(like)))
    if category:
        query = query.where(Api.category == category)
    if max_price is not None:
        query = query.where(min_price <= max_price)
    if min_rating is not None:
        query = query.where(avg_rating >= min_rating)
    order = {"trending": [week_calls.desc(), Api.approved_at.desc()], "newest": [Api.approved_at.desc()],
             "rating": [avg_rating.desc().nulls_last(), review_count.desc()], "price": [min_price.asc().nulls_last()]}
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    query = query.order_by(*order.get(sort, order["trending"]), Api.id).limit(24).offset((max(page, 1) - 1) * 24)
    return {"items": await cards(db, query), "total": total, "page": max(page, 1), "categories": CATEGORIES}


async def approved(db: AsyncSession, provider: str, slug: str) -> Api:
    api = await db.scalar(select(Api).join(User, User.id == Api.owner_id)
                          .where(User.username == provider, User.suspended.is_(False), Api.slug == slug,
                                 Api.status == "approved"))
    if not api:
        raise HTTPException(404, "API not found.")
    return api


async def can_review(db: AsyncSession, api: Api, user_id: int) -> bool:
    """Real subscribers only: subscribed, has made a successful call, and is not the owner."""
    if api.owner_id == user_id:
        return False
    subscribed = await db.scalar(select(Subscription.id).where(
        Subscription.api_id == api.id, Subscription.user_id == user_id, Subscription.status != "refunded").limit(1))
    called = await db.scalar(select(RequestLog.id).where(
        RequestLog.api_id == api.id, RequestLog.user_id == user_id, RequestLog.status < 400).limit(1))
    return bool(subscribed and called)


@router.get("/apis/{provider}/{slug}")
async def detail(provider: str, slug: str, s: LoginSession | None = Depends(optional_session),
                 db: AsyncSession = Depends(get_db)):
    api = await approved(db, provider, slug)
    reviews = (await db.execute(select(Review, User.username).join(User, User.id == Review.user_id)
                                .where(Review.api_id == api.id).order_by(Review.id.desc()).limit(50))).all()
    changes = await db.scalars(select(Changelog).where(Changelog.api_id == api.id).order_by(Changelog.id.desc()).limit(30))
    mine = None
    if s:
        sub = await db.scalar(select(Subscription).where(Subscription.api_id == api.id, Subscription.user_id == s.user_id,
                                                         Subscription.status == "active"))
        if sub:
            mine = {"plan_id": sub.plan_id, "used": sub.used, "quota": sub.quota, "period_end": sub.period_end}
    # base_url and secret_headers are deliberately absent.
    return {
        "name": api.name, "slug": api.slug, "provider": provider, "category": api.category, "summary": api.summary,
        "description": api.description, "docs": api.docs,
        "gateway_url": f"{get_settings().public_url.rstrip('/')}/gateway/{provider}/{api.slug}",
        "endpoints": [{"method": e.method, "path": e.path, "summary": e.summary, "params": e.params,
                       "sample_response": e.sample_response, "errors": e.errors} for e in api.endpoints],
        "plans": [{"id": p.id, "name": p.name, "price_paise": p.price_paise, "monthly_quota": p.monthly_quota,
                   "rate_per_min": p.rate_per_min} for p in api.plans if p.active],
        "stats": (await health(db, [api.id])).get(api.id),
        "reviews": [{"username": u, "rating": r.rating, "body": r.body, "created_at": r.created_at} for r, u in reviews],
        "changelog": [{"version": c.version, "body": c.body, "created_at": c.created_at} for c in changes],
        "subscription": mine, "can_review": bool(s) and await can_review(db, api, s.user_id),
        "is_owner": bool(s) and s.user_id == api.owner_id,
    }


class ReviewBody(BaseModel):
    rating: int = Field(ge=1, le=5)
    body: str = Field("", max_length=1000)


@router.post("/apis/{provider}/{slug}/reviews")
async def review(provider: str, slug: str, data: ReviewBody, user: User = Depends(current_user),
                 db: AsyncSession = Depends(get_db)):
    api = await approved(db, provider, slug)
    if not await can_review(db, api, user.id):
        raise HTTPException(403, "Only subscribers who have called this API can review it.")
    row = await db.scalar(select(Review).where(Review.api_id == api.id, Review.user_id == user.id))
    if row:
        row.rating, row.body = data.rating, data.body.strip()
    else:
        db.add(Review(api_id=api.id, user_id=user.id, rating=data.rating, body=data.body.strip()))
    await db.commit()
    return {"ok": True}


class MessageBody(BaseModel):
    email: str = Field("", max_length=254)
    reason: str = Field(min_length=10, max_length=2000)
    captcha: str = ""


async def store_message(request: Request, db: AsyncSession, data: MessageBody, api_id: int | None):
    check_csrf(request)
    ip = client_ip(request)
    await hit(f"report:{ip}", 5, 3600)
    await turnstile.verify(data.captcha, ip)
    db.add(Report(api_id=api_id, email=data.email.strip(), reason=data.reason.strip()))
    await db.commit()
    return {"ok": True}


@router.post("/apis/{provider}/{slug}/report")
async def report(provider: str, slug: str, data: MessageBody, request: Request, db: AsyncSession = Depends(get_db)):
    api = await approved(db, provider, slug)
    return await store_message(request, db, data, api.id)


@router.post("/contact")
async def contact(data: MessageBody, request: Request, db: AsyncSession = Depends(get_db)):
    return await store_message(request, db, data, None)


@router.get("/providers/{username}")
async def provider_profile(username: str, db: AsyncSession = Depends(get_db)):
    user = await db.scalar(select(User).where(User.username == username, User.email_verified, User.suspended.is_(False)))
    if not user:
        raise HTTPException(404, "Provider not found.")
    return {"username": user.username, "avatar": user.avatar, "bio": user.bio, "joined": user.created_at,
            "apis": await cards(db, listed().where(Api.owner_id == user.id).order_by(Api.approved_at.desc()))}


@router.get("/status")
async def status(db: AsyncSession = Depends(get_db)):
    async def ok(check):
        try:
            await check()
            return True
        except Exception:
            return False
    rows = (await db.execute(listed().order_by(Api.name).limit(200))).all()
    stats = await health(db, [r[0].id for r in rows])
    return {"checked_at": now(),
            "services": {"database": await ok(lambda: db.execute(select(1))), "rate_limiter": await ok(redis.ping)},
            "apis": [{"name": r[0].name, "provider": r[0].owner.username, "slug": r[0].slug,
                      "stats": stats.get(r[0].id)} for r in rows]}
