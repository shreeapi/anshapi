import json
from datetime import timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_db
from ..deps import client_ip, current_user
from ..models import ApiKey, User, now
from ..security import sha256
from ..services import gateway, ratelimit
from ..services.gateway import GatewayError

router = APIRouter()


async def read_body(request: Request) -> bytes:
    limit, data = get_settings().max_request_bytes, bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            raise GatewayError(413, "request_too_large", "Request body is too large.")
    return bytes(data)


def error(e: GatewayError) -> JSONResponse:
    return JSONResponse(e.payload(), e.status, headers=e.headers())


@router.api_route("/gateway/{provider}/{slug}/{path:path}", methods=list(gateway.METHODS))
async def proxy(provider: str, slug: str, path: str, request: Request, db: AsyncSession = Depends(get_db)):
    try:
        ip = client_ip(request)
        if wait := await ratelimit.take({f"ip:{ip}": get_settings().ip_rate_per_min}):
            raise GatewayError(429, "rate_limited", "Too many requests.", wait)
        raw = request.headers.get("x-api-key", "")
        key = await db.scalar(select(ApiKey).where(ApiKey.key_hash == sha256(raw))) if raw else None
        if not key or key.revoked_at:
            raise GatewayError(401, "invalid_key", "Missing or invalid X-API-Key.")
        if not gateway.ip_allowed(ip, key.ip_allowlist):
            raise GatewayError(403, "ip_not_allowed", "This key cannot be used from your IP address.")
        user = await db.get(User, key.user_id)
        if user.suspended:
            raise GatewayError(403, "account_suspended", "This account is suspended.")
        lowered = request.scope.get("raw_path", b"").lower()
        if b"%2f" in lowered or b"%5c" in lowered:
            raise GatewayError(400, "bad_path", "Encoded slashes are not allowed.")
        api = await gateway.find_api(db, provider, slug)
        if not api:
            raise GatewayError(404, "unknown_api", "No such API.")
        if not key.last_used_at or now() - key.last_used_at > timedelta(minutes=1):
            key.last_used_at = now()
            await db.commit()
        status, headers, content = await gateway.call(
            db, user_id=user.id, key_id=str(key.id), api=api, provider=provider, method=request.method, path=path,
            query=request.url.query, headers=request.headers, body=await read_body(request))
    except GatewayError as e:
        return error(e)
    return Response(content, status, headers={**headers, "content-security-policy": "sandbox; default-src 'none'"})


class TryBody(BaseModel):
    method: str = Field(max_length=7)
    path: str = Field(max_length=600)
    query: dict[str, str] = {}
    body: str = Field("", max_length=100_000)


@router.post("/api/try/{provider}/{slug}")
async def try_it(provider: str, slug: str, data: TryBody, user: User = Depends(current_user),
                 db: AsyncSession = Depends(get_db)):
    """'Try it' on the API page: uses the signed-in user's subscription, so no key is exposed to the page."""
    api = await gateway.find_api(db, provider, slug)
    if not api:
        return JSONResponse({"detail": "No such API."}, 404)
    try:
        status, headers, content = await gateway.call(
            db, user_id=user.id, key_id=f"web{user.id}", api=api, provider=provider, method=data.method.upper(),
            path=data.path, query=urlencode(data.query),
            headers={"content-type": "application/json", "accept": "*/*"}, body=data.body.encode())
    except GatewayError as e:
        status, headers, content = e.status, e.headers(), json.dumps(e.payload()).encode()
    return {"status": status, "headers": headers, "body": content[:100_000].decode("utf-8", "replace")}
