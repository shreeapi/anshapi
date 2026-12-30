from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import RequestLog, now

CATEGORIES = ["AI and ML", "Data", "Developer tools", "Finance", "Location", "Media", "Messaging",
              "Text and language", "Utilities", "Weather"]


async def health(db: AsyncSession, api_ids: list[int]) -> dict[int, dict]:
    """Uptime and latency from real gateway traffic over 30 days. No traffic means no number."""
    if not api_ids:
        return {}
    rows = await db.execute(select(
        RequestLog.api_id, func.count(), func.count().filter(RequestLog.status < 500),
        func.percentile_cont(0.5).within_group(RequestLog.latency_ms),
        func.percentile_cont(0.95).within_group(RequestLog.latency_ms),
    ).where(RequestLog.api_id.in_(api_ids), RequestLog.created_at > now() - timedelta(days=30))
        .group_by(RequestLog.api_id))
    return {i: {"calls": n, "uptime": round(100 * ok / n, 2), "p50": int(p50), "p95": int(p95)}
            for i, n, ok, p50, p95 in rows}
