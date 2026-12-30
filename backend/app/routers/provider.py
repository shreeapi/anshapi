import re
import asyncio
from urllib.parse import quote, urlencode, urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_db
from ..deps import current_user, hit
from ..models import Api, Changelog, Endpoint, Plan, Subscription, User, now
from ..security import decrypt, encrypt, token
from ..services import domains, openapi, policy, ssrf
from ..services.catalog import CATEGORIES
from ..services.rewrite import Leak, Rewriter, registrable

router = APIRouter(prefix="/api/provider", tags=["provider"])

SEGMENT = r"(?:\{[A-Za-z_][A-Za-z0-9_]{0,39}\}|[A-Za-z0-9._~-]+)"
PATH = re.compile(rf"^/(?:{SEGMENT}(?:/{SEGMENT})*/?)?$")
HEADER = re.compile(r"^[A-Za-z0-9-]{1,60}$")
BANNED_HEADERS = {"host", "content-length", "transfer-encoding", "connection", "upgrade", "te", "trailer",
                  "accept-encoding", "cookie"}


class Param(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    location: str = Field("query", alias="in", pattern="^(query|path|body)$")
    type: str = Field("string", max_length=20)
    required: bool = False
    description: str = Field("", max_length=200)


class ErrorDoc(BaseModel):
    status: int = Field(ge=400, le=599)
    meaning: str = Field("", max_length=200)


class EndpointIn(BaseModel):
    method: str = Field(pattern="^(GET|POST|PUT|PATCH|DELETE)$")
    path: str = Field(max_length=300)
    summary: str = Field("", max_length=200)
    params: list[Param] = Field(default=[], max_length=40)
    sample_response: str = Field("", max_length=5000)
    errors: list[ErrorDoc] = Field(default=[], max_length=15)

    @field_validator("path")
    @classmethod
    def check_path(cls, v):
        if not PATH.match(v) or any(s in (".", "..") for s in v.split("/")):
            raise ValueError("Use paths like /items/{id}")
        return v


class ApiIn(BaseModel):
    name: str = Field(min_length=3, max_length=80)
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,49}$")
    category: str
    summary: str = Field(min_length=10, max_length=200)
    description: str = Field("", max_length=5000)
    docs: str = Field("", max_length=20000)
    base_url: str = Field(max_length=500)
    secret_headers: dict[str, str] | None = None  # None = keep what is stored
    endpoints: list[EndpointIn] = Field(min_length=1, max_length=100)

    @field_validator("category")
    @classmethod
    def check_category(cls, v):
        if v not in CATEGORIES:
            raise ValueError("Unknown category")
        return v

    @field_validator("secret_headers")
    @classmethod
    def check_headers(cls, v):
        if v is None:
            return v
        if len(v) > 10:
            raise ValueError("At most 10 secret headers")
        for k, val in v.items():
            if not HEADER.match(k) or k.lower() in BANNED_HEADERS or len(val) > 2000 or any(c in val for c in "\r\n\0"):
                raise ValueError(f"Header {k[:40]!r} is not allowed")
        return v


def require_verified(user: User):
    if not user.email_verified:
        raise HTTPException(403, "Verify your email before publishing.")


async def clean_base(url: str) -> str:
    parts = urlsplit(url.strip())
    if parts.query or parts.fragment:
        raise HTTPException(422, "Base URL must not contain ? or #.")
    try:
        u, _ = await ssrf.check_url(url.strip())
    except ssrf.Blocked as e:
        raise HTTPException(422, f"Base URL: {e}")
    ours = registrable(urlsplit(get_settings().public_url).hostname)
    if registrable(u.host) == ours:
        raise HTTPException(422, "Base URL cannot point at AnshAPI.")
    return str(u).rstrip("/")


async def own_api(db: AsyncSession, user: User, api_id: int) -> Api:
    api = await db.scalar(select(Api).where(Api.id == api_id, Api.owner_id == user.id))
    if not api:
        raise HTTPException(404, "API not found.")
    return api


def owner_view(a: Api) -> dict:
    host = urlsplit(a.base_url).hostname
    return {"id": a.id, "slug": a.slug, "name": a.name, "category": a.category, "summary": a.summary,
            "description": a.description, "docs": a.docs, "base_url": a.base_url, "status": a.status,
            "review_note": a.review_note, "revision": a.revision, "policy_flags": a.policy_flags,
            "secret_header_names": list(decrypt(a.secret_headers, {})),
            "verified": a.verified_host == host, "tested": a.tested_at is not None,
            "verification": {"host": host, "txt_name": f"_anshapi.{host}", "value": f"anshapi-verify={a.verify_token}",
                             "file_url": f"https://{host}{domains.WELL_KNOWN}"},
            "endpoints": [{"method": e.method, "path": e.path, "summary": e.summary, "params": e.params,
                           "sample_response": e.sample_response, "errors": e.errors} for e in a.endpoints],
            "plans": [{"id": p.id, "name": p.name, "price_paise": p.price_paise, "monthly_quota": p.monthly_quota,
                       "rate_per_min": p.rate_per_min} for p in a.plans if p.active]}


def endpoint_rows(items: list[EndpointIn]) -> list[Endpoint]:
    if len({(e.method, e.path) for e in items}) != len(items):
        raise HTTPException(422, "Each method and path can appear once.")
    return [Endpoint(method=e.method, path=e.path, summary=e.summary, sample_response=e.sample_response,
                     params=[p.model_dump(by_alias=True) for p in e.params],
                     errors=[x.model_dump() for x in e.errors]) for e in items]


def scrubber(base: str, username: str, slug: str) -> Rewriter:
    return Rewriter(base, f"{get_settings().public_url.rstrip('/')}/gateway/{username}/{slug}")


def scrub(data: ApiIn, base: str, username: str) -> ApiIn:
    """Public text must not name the provider's domain either (OpenAPI files usually do)."""
    clean = scrubber(base, username, data.slug).walk(
        data.model_dump(by_alias=True, exclude={"base_url", "secret_headers", "slug", "category"}))
    return ApiIn.model_validate({**clean, "base_url": data.base_url, "secret_headers": data.secret_headers,
                                 "slug": data.slug, "category": data.category})


async def paid_until(db: AsyncSession, api_id: int):
    """Lock the API against new purchases and return when the last paid period ends."""
    await db.execute(select(Api.id).where(Api.id == api_id).with_for_update())
    return await db.scalar(select(func.max(Subscription.period_end)).where(
        Subscription.api_id == api_id, Subscription.status == "active", Subscription.price_paise > 0,
        Subscription.period_end > now()))


def screen(data: ApiIn) -> list[str]:
    return policy.screen(data.name, data.summary, data.description, data.docs, data.slug,
                         *[f"{e.path} {e.summary}" for e in data.endpoints])


@router.get("/apis")
async def my_apis(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    return [owner_view(a) for a in await db.scalars(select(Api).where(Api.owner_id == user.id).order_by(Api.id.desc()))]


@router.post("/apis", status_code=201)
async def create(data: ApiIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_verified(user)
    await hit(f"newapi:{user.id}", 20, 3600)
    if await db.scalar(select(func.count()).select_from(Api).where(Api.owner_id == user.id)) >= 25:
        raise HTTPException(409, "You can have at most 25 APIs.")
    if await db.scalar(select(Api.id).where(Api.owner_id == user.id, Api.slug == data.slug)):
        raise HTTPException(409, "You already have an API with that slug.")
    base = await clean_base(data.base_url)
    data = scrub(data, base, user.username)
    api = Api(owner_id=user.id, slug=data.slug, name=data.name, category=data.category, summary=data.summary,
              description=data.description, docs=data.docs, base_url=base,
              secret_headers=encrypt(data.secret_headers or {}), policy_flags=screen(data), verify_token=token(24),
              endpoints=endpoint_rows(data.endpoints), plans=[])
    db.add(api)
    await db.commit()
    await db.refresh(api, ["owner"])
    return owner_view(api)


def signature(endpoints) -> set:
    return {(e.method, e.path) for e in endpoints}


@router.put("/apis/{api_id}")
async def update(api_id: int, data: ApiIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_verified(user)
    api = await own_api(db, user, api_id)
    if api.status == "suspended":
        raise HTTPException(409, "This API is suspended. Contact support.")
    base = await clean_base(data.base_url) if data.base_url.rstrip("/") != api.base_url else api.base_url
    routes_changed = base != api.base_url or signature(data.endpoints) != signature(api.endpoints)
    if data.slug != api.slug and api.approved_at:
        raise HTTPException(409, "The slug cannot change after approval; it is part of your public URL.")
    data = scrub(data, base, user.username)
    flags = screen(data)
    sold_until = await paid_until(db, api.id)
    if sold_until and (routes_changed or (flags and api.status == "approved")):
        raise HTTPException(409, f"Paid subscribers have access until {sold_until:%d %b %Y}. You cannot change the "
                                 "base URL or endpoints, or add flagged text, until then. Publish it as a new API.")
    if urlsplit(base).hostname != urlsplit(api.base_url).hostname:
        api.verified_host = None
        if data.secret_headers is None:
            api.secret_headers = encrypt({})  # never send old secrets to a new host
    for field in ("slug", "name", "category", "summary", "description", "docs"):
        setattr(api, field, getattr(data, field))
    api.base_url = base
    if data.secret_headers is not None:
        api.secret_headers = encrypt(data.secret_headers)
    rows = endpoint_rows(data.endpoints)
    api.endpoints.clear()
    await db.flush()
    api.endpoints.extend(rows)
    api.policy_flags = flags
    api.revision += 1
    if routes_changed:  # anything that changes where traffic goes needs a new test and review
        api.status, api.tested_at = "draft", None
    elif api.policy_flags and api.status == "approved":
        api.status = "pending"
    await db.commit()
    return owner_view(api)


@router.delete("/apis/{api_id}")
async def remove(api_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    api = await own_api(db, user, api_id)
    if sold_until := await paid_until(db, api.id):
        for p in api.plans:
            p.active = False
        await db.commit()
        return {"ok": True, "message": f"New sales stopped. The API stays online for paid subscribers until "
                                       f"{sold_until:%d %b %Y}; unpublish it after that."}
    if api.approved_at or api.plans:
        if api.status == "suspended":
            raise HTTPException(409, "This API is suspended.")
        api.status = "draft"  # unpublish; history and subscriptions are kept
    else:
        await db.delete(api)
    await db.commit()
    return {"ok": True}


class ImportBody(BaseModel):
    spec: str = Field(max_length=openapi.MAX_SPEC)


@router.post("/import")
async def import_spec(body: ImportBody, user: User = Depends(current_user)):
    await hit(f"import:{user.id}", 30, 3600)
    try:
        return openapi.parse(body.spec)
    except (ValueError, TypeError, AttributeError, KeyError) as e:
        raise HTTPException(422, str(e) if isinstance(e, ValueError) else "The OpenAPI document is malformed.")


class VerifyBody(BaseModel):
    method: str = Field(pattern="^(dns|file)$")


@router.post("/apis/{api_id}/verify")
async def verify_domain(api_id: int, body: VerifyBody, user: User = Depends(current_user),
                        db: AsyncSession = Depends(get_db)):
    api = await own_api(db, user, api_id)
    await hit(f"verifydomain:{user.id}", 20, 600)
    host = urlsplit(api.base_url).hostname
    if not await domains.verify(host, api.verify_token, body.method):
        raise HTTPException(400, "Verification record not found yet. DNS changes can take a few minutes.")
    api.verified_host = host
    await db.commit()
    return owner_view(api)


class TestBody(BaseModel):
    method: str
    path: str = Field(max_length=300)  # concrete path, e.g. /items/42
    query: dict[str, str] = {}
    body: str = Field("", max_length=100_000)


@router.post("/apis/{api_id}/test")
async def test_call(api_id: int, data: TestBody, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    from ..services.gateway import find_endpoint
    api = await own_api(db, user, api_id)
    if api.verified_host != urlsplit(api.base_url).hostname:
        raise HTTPException(409, "Verify domain ownership first.")
    await hit(f"test:{user.id}", 20, 600)
    endpoint, upstream = find_endpoint(api, data.method.upper(), data.path)
    if not endpoint:
        raise HTTPException(422, "That does not match any of your endpoints.")
    secrets_ = decrypt(api.secret_headers, {})
    headers = {"user-agent": "AnshAPI-Gateway/1.0", "content-type": "application/json", **secrets_}
    url = api.base_url + upstream + (f"?{urlencode(data.query)}" if data.query else "")
    try:
        r = await ssrf.fetch(data.method.upper(), url, headers, data.body.encode())
    except ssrf.Blocked as e:
        return {"ok": False, "status": None, "body": str(e)}
    except ssrf.UpstreamError as e:
        return {"ok": False, "status": None, "body": f"Request failed: {e}"}
    public = f"{get_settings().public_url}/gateway/{quote(user.username)}/{api.slug}"
    rw = Rewriter(api.base_url, public, list(secrets_.values()), r.ips)
    try:
        content, _ = await asyncio.to_thread(rw.body, r.content, r.headers.get("content-type", ""))
    except Leak:
        return {"ok": False, "status": r.status,
                "body": "The binary response embeds your domain or a secret, so buyers would never receive it."}
    if r.status < 400:
        api.tested_at = now()
        await db.commit()
    return {"ok": r.status < 400, "status": r.status, "body": content[:20_000].decode("utf-8", "replace")}


@router.post("/apis/{api_id}/submit")
async def submit(api_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    require_verified(user)
    api = await own_api(db, user, api_id)
    if api.status not in ("draft", "rejected"):
        raise HTTPException(409, f"This API is already {api.status}.")
    missing = []
    if api.verified_host != urlsplit(api.base_url).hostname:
        missing.append("domain verification")
    if not api.tested_at:
        missing.append("a successful test call")
    if not any(p.active for p in api.plans):
        missing.append("at least one plan")
    if missing:
        raise HTTPException(409, "Still needed: " + ", ".join(missing) + ".")
    api.status, api.review_note = "pending", ""
    await db.commit()
    return owner_view(api)


class PlanIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    price_paise: int = Field(ge=0, le=10_000_000)
    monthly_quota: int = Field(gt=0, le=100_000_000)
    rate_per_min: int = Field(gt=0, le=3000)

    @field_validator("price_paise")
    @classmethod
    def price(cls, v):
        if v and v < 1000:
            raise ValueError("Paid plans start at Rs 10")
        return v


class PlansBody(BaseModel):
    plans: list[PlanIn] = Field(min_length=1, max_length=5)


@router.put("/apis/{api_id}/plans")
async def set_plans(api_id: int, body: PlansBody, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    api = await own_api(db, user, api_id)
    # Old plans are retired, not edited: existing subscribers keep the terms they paid for.
    existing = {(p.name, p.price_paise, p.monthly_quota, p.rate_per_min): p for p in api.plans}
    for p in api.plans:
        p.active = False
    for p in body.plans:
        key = (p.name, p.price_paise, p.monthly_quota, p.rate_per_min)
        if key in existing:
            existing[key].active = True
        else:
            api.plans.append(Plan(api_id=api.id, **p.model_dump()))
    await db.commit()
    return owner_view(api)


class ChangeBody(BaseModel):
    version: str = Field(min_length=1, max_length=30)
    body: str = Field(min_length=3, max_length=2000)


@router.post("/apis/{api_id}/changelog")
async def changelog(api_id: int, data: ChangeBody, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    api = await own_api(db, user, api_id)
    if policy.screen(data.body):
        raise HTTPException(422, "This entry mentions something our acceptable use policy bans.")
    rw = scrubber(api.base_url, user.username, api.slug)
    db.add(Changelog(api_id=api.id, version=rw.text(data.version)[:30], body=rw.text(data.body)[:2000]))
    await db.commit()
    return {"ok": True}


@router.get("/subscribers")
async def subscribers(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    rows = await db.execute(select(Subscription, Api.name, User.username)
                            .join(Api, Api.id == Subscription.api_id).join(User, User.id == Subscription.user_id)
                            .where(Api.owner_id == user.id, Subscription.status == "active")
                            .order_by(Subscription.id.desc()).limit(500))
    return [{"id": s.id, "username": u, "api": n, "plan": s.plan.name, "used": s.used, "quota": s.quota,
             "since": s.created_at, "period_end": s.period_end} for s, n, u in rows]
