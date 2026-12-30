import io
import os
import re

from cryptography.fernet import Fernet

os.environ.update(
    ENV="test", SECRET_KEY="t" * 40, ENCRYPTION_KEY=Fernet.generate_key().decode(),
    PUBLIC_URL="https://anshapi.tech", TURNSTILE_SECRET="", SHREEPAY_API_KEY="test-key",
    AVATAR_DIR="/tmp/anshapi-test-avatars", STATIC_DIR="/tmp/anshapi-no-static",
)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://postgres@127.0.0.1:5433/anshapi_test")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/15")

import httpx
import pytest
from PIL import Image

from app.db import SessionLocal, engine, redis
from app.main import app
from app.models import Base
from app.services import mail


@pytest.fixture(scope="session", autouse=True)
async def schema():
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.drop_all)
        await c.run_sync(Base.metadata.create_all)
    yield


@pytest.fixture(autouse=True)
async def clean(schema):
    async with engine.begin() as c:
        names = ", ".join(t.name for t in Base.metadata.sorted_tables)
        await c.exec_driver_sql(f"TRUNCATE {names} RESTART IDENTITY CASCADE")
    await redis.flushdb()
    mail.outbox.clear()


@pytest.fixture
async def db():
    async with SessionLocal() as session:
        yield session


def png(size=(40, 40)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (10, 100, 100)).save(out, "PNG")
    return out.getvalue()


class Browser(httpx.AsyncClient):
    """Test client that behaves like the frontend: keeps cookies and echoes the CSRF token."""

    def __init__(self, ip="203.0.113.10"):
        super().__init__(transport=httpx.ASGITransport(app=app), base_url="https://anshapi.tech",
                         headers={"x-real-ip": ip})

    async def send_json(self, method, url, **kw):
        if "__Host-anshapi_csrf" not in self.cookies:
            await self.get("/api/auth/csrf")
        headers = {"x-csrf-token": self.cookies["__Host-anshapi_csrf"], **kw.pop("headers", {})}
        return await self.request(method, url, headers=headers, **kw)

    async def signup(self, username, password="correct-horse-battery", avatar=None):
        return await self.send_json("POST", "/api/auth/signup",
                                    data={"username": username, "email": f"{username}@gmail.com", "password": password},
                                    files={"avatar": ("a.png", avatar or png(), "image/png")})

    async def register(self, username):
        r = await self.signup(username)
        assert r.status_code == 201, r.text
        code = re.search(r"\b(\d{6})\b", mail.outbox[-1][2]).group(1)
        r = await self.send_json("POST", "/api/auth/verify-email", json={"email": f"{username}@gmail.com", "code": code})
        assert r.status_code == 200, r.text
        return r.json()["user"]


@pytest.fixture
async def browser():
    async with Browser() as c:
        yield c
