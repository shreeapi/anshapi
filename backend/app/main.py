import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse

from .config import get_settings
from .routers import account, admin, auth, billing, catalog, gateway, provider
from .services import payments

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # request lines would log provider hosts
s = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    task = asyncio.create_task(payments.poller()) if s.env != "test" else None
    yield
    if task:
        task.cancel()


app = FastAPI(title="AnshAPI", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
for r in (auth, account, admin, billing, catalog, gateway, provider):
    app.include_router(r.router)

CSP = ("default-src 'self'; script-src 'self' https://challenges.cloudflare.com; "
       "frame-src https://challenges.cloudflare.com; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
       "connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    length = request.headers.get("content-length", "0")
    limit = 3_000_000  # avatar (2 MB) or an OpenAPI file
    if not length.isdigit() or int(length) > limit:
        return JSONResponse({"detail": "Request body too large."}, 413)
    response = await call_next(request)
    if not request.url.path.startswith("/gateway/"):
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if s.is_production:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


@app.exception_handler(RequestValidationError)
async def invalid(_: Request, exc: RequestValidationError):
    first = exc.errors()[0]
    return JSONResponse({"detail": f"{first['loc'][-1]}: {first['msg']}"}, 422)


@app.get("/api/health")
async def health():
    return {"ok": True}


@app.get("/api/avatars/{name}")
async def avatar(name: str):
    path = Path(s.avatar_dir) / name
    if not name.endswith(".webp") or not name[:-5].isalnum() or not path.is_file():
        raise HTTPException(404, "Not found.")
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.get("/{path:path}", include_in_schema=False)
async def spa(path: str):
    """Serve the built frontend; unknown non-API paths fall back to index.html."""
    if path.startswith(("api/", "gateway/")):
        raise HTTPException(404, "Not found.")
    root = Path(s.static_dir).resolve()
    target = (root / path).resolve()
    if path and target.is_relative_to(root) and target.is_file():
        cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
        return FileResponse(target, headers={"Cache-Control": cache})
    if (root / "index.html").is_file():
        return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})
    raise HTTPException(404, "Not found.")
