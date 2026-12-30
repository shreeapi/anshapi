"""Client for ShreePay (server-to-server, Bearer key). Amounts go out as decimal rupee strings."""
import httpx

from ..config import get_settings


class ShreePayError(Exception):
    def __init__(self, code: str, status: int = 502):
        super().__init__(code)
        self.code, self.status = code, status


def rupees(paise: int) -> str:
    return f"{paise // 100}.{paise % 100:02d}"


def make_client() -> httpx.AsyncClient:
    s = get_settings()
    return httpx.AsyncClient(base_url=s.shreepay_url, timeout=25,
                             headers={"authorization": f"Bearer {s.shreepay_api_key}"})


async def _post(path: str, payload: dict) -> dict:
    try:
        async with make_client() as c:
            r = await c.post(path, json=payload)
        data = r.json()
    except (httpx.HTTPError, ValueError):
        raise ShreePayError("UNREACHABLE")
    if r.status_code >= 300 or not data.get("success") or not isinstance(data.get("data"), dict):
        raise ShreePayError((data.get("error") or {}).get("code", "ERROR"), r.status_code)
    return data["data"]


async def create(order_id: str, paise: int) -> dict:
    return await _post("/api/v1/payments/create", {"orderId": order_id, "amount": rupees(paise)})


async def verify(order_id: str) -> dict:
    return await _post("/api/v1/payments/verify", {"orderId": order_id})
