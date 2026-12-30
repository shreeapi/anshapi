import io
import re

import pyotp
from PIL import Image
from sqlalchemy import select

from app.models import User
from app.services import avatars, mail
from tests.conftest import Browser

PW = "correct-horse-battery"


async def test_signup_verify_login_by_username_or_email(browser, db):
    user = await browser.register("asha")
    assert (await browser.get("/api/auth/me")).json()["user"]["username"] == "asha"
    stored = await db.scalar(select(User))
    assert stored.password_hash.startswith("$argon2id$") and user["avatar"].endswith(".webp")
    for ident in ("asha", "ASHA@gmail.com"):
        async with Browser() as other:
            r = await other.send_json("POST", "/api/auth/login", json={"login": ident, "password": PW})
            assert r.status_code == 200 and r.json()["user"]["id"] == user["id"]


async def test_session_cookie_flags(browser):
    await browser.signup("asha")
    code = re.search(r"\d{6}", mail.outbox[-1][2]).group()
    r = await browser.send_json("POST", "/api/auth/verify-email", json={"email": "asha@gmail.com", "code": code})
    cookie = next(c for c in r.headers.get_list("set-cookie") if c.startswith("__Host-anshapi_session"))
    assert "HttpOnly" in cookie and "Secure" in cookie and "samesite=lax" in cookie.lower()


async def test_csrf_and_origin_required(browser):
    await browser.register("asha")
    assert (await browser.post("/api/auth/logout")).status_code == 403
    r = await browser.send_json("POST", "/api/auth/logout", headers={"origin": "https://evil.example"})
    assert r.status_code == 403
    assert (await browser.send_json("POST", "/api/auth/logout")).status_code == 200
    assert (await browser.get("/api/auth/sessions")).status_code == 401


async def test_lockout_after_five_failures(browser):
    await browser.register("asha")
    async with Browser() as other:
        for _ in range(5):
            r = await other.send_json("POST", "/api/auth/login", json={"login": "asha", "password": "wrong-password"})
            assert r.status_code == 401
        r = await other.send_json("POST", "/api/auth/login", json={"login": "asha@gmail.com", "password": PW})
        assert r.status_code == 429 and int(r.headers["retry-after"]) > 0


async def test_only_gmail_and_weak_password_rejected(browser):
    r = await browser.send_json("POST", "/api/auth/signup",
                                data={"username": "bob", "email": "bob@yahoo.com", "password": PW},
                                files={"avatar": ("a.png", b"x", "image/png")})
    assert r.status_code == 422
    assert (await browser.signup("bob", password="short")).status_code == 422


async def test_avatar_checks_real_type_size_and_strips_metadata(browser):
    assert (await browser.signup("bob", avatar=b"<?php echo 1; ?>")).status_code == 400
    gif = io.BytesIO()
    Image.new("RGB", (4, 4)).save(gif, "GIF")
    assert (await browser.signup("carl", avatar=gif.getvalue())).status_code == 400
    assert (await browser.signup("dina", avatar=b"0" * (2 * 1024 * 1024 + 1))).status_code == 413
    src, exif = io.BytesIO(), Image.Exif()
    exif[0x010E] = "secret location"
    Image.new("RGB", (500, 300)).save(src, "JPEG", exif=exif)
    out = avatars.process(src.getvalue())
    assert b"secret location" not in out and Image.open(io.BytesIO(out)).size == (256, 256)


async def test_otp_is_attempt_limited(browser):
    await browser.signup("asha")
    real = re.search(r"\d{6}", mail.outbox[-1][2]).group()
    wrong = "000000" if real != "000000" else "111111"
    for _ in range(5):
        await browser.send_json("POST", "/api/auth/verify-email", json={"email": "asha@gmail.com", "code": wrong})
    r = await browser.send_json("POST", "/api/auth/verify-email", json={"email": "asha@gmail.com", "code": real})
    assert r.status_code == 400


async def test_password_reset_ends_sessions(browser):
    await browser.register("asha")
    async with Browser() as other:
        await other.send_json("POST", "/api/auth/forgot", json={"email": "asha@gmail.com"})
        code = re.search(r"\d{6}", mail.outbox[-1][2]).group()
        r = await other.send_json("POST", "/api/auth/reset",
                                  json={"email": "asha@gmail.com", "code": code, "password": "a-brand-new-passphrase"})
        assert r.status_code == 200
    assert (await browser.get("/api/auth/me")).json()["user"] is None


async def test_two_factor_and_session_revoke(browser):
    await browser.register("asha")
    secret = (await browser.send_json("POST", "/api/auth/2fa/setup")).json()["secret"]
    r = await browser.send_json("POST", "/api/auth/2fa/enable",
                                json={"code": pyotp.TOTP(secret).now(), "password": PW})
    assert r.status_code == 200
    async with Browser() as other:
        r = await other.send_json("POST", "/api/auth/login", json={"login": "asha", "password": PW})
        assert r.json() == {"totp_required": True}
        assert (await other.get("/api/auth/me")).json()["user"] is None
        import time
        code = pyotp.TOTP(secret).at(time.time() + 30)  # the current code was consumed above
        r = await other.send_json("POST", "/api/auth/login", json={"login": "asha", "password": PW, "totp": code})
        assert r.status_code == 200, r.text
        rows = (await browser.get("/api/auth/sessions")).json()
        target = next(s for s in rows if not s["current"])
        assert (await browser.send_json("DELETE", f"/api/auth/sessions/{target['id']}")).status_code == 200
        assert (await other.get("/api/auth/me")).json()["user"] is None
