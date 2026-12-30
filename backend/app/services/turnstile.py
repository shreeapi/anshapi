import httpx
from fastapi import HTTPException

from ..config import get_settings


async def verify(response_token: str, ip: str) -> None:
    secret = get_settings().turnstile_secret
    if not secret:  # only possible outside production (see config validation)
        return
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post("https://challenges.cloudflare.com/turnstile/v0/siteverify",
                             data={"secret": secret, "response": response_token, "remoteip": ip})
        ok = r.json().get("success") is True
    except (httpx.HTTPError, ValueError):
        ok = False
    if not ok:
        raise HTTPException(400, "Captcha check failed. Try again.")
