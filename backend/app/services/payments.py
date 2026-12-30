import asyncio
import logging
from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import SessionLocal, redis
from ..models import Notification, Order, now
from . import ledger, shreepay

log = logging.getLogger("anshapi.payments")
EXPIRE_AFTER = timedelta(hours=25)  # ShreePay orders live for 24h
VERIFY_PER_MIN = 25                 # ShreePay allows 30/min per key


MANUAL_PER_MIN = 15  # the rest of the budget is reserved for the poller


async def _count(key: str) -> int:
    async with redis.pipeline(transaction=True) as p:
        p.set(key, 0, ex=60, nx=True)
        p.incr(key)
        _, count = await p.execute()
    return count


async def verify_slot(manual: bool = False) -> bool:
    if manual and await _count("shreepay:manual") > MANUAL_PER_MIN:
        return False
    return await _count("shreepay:verify") <= VERIFY_PER_MIN


async def check_order(db: AsyncSession, order_pk: int) -> Order:
    """Ask ShreePay about one order and credit it exactly once."""
    order = await db.get(Order, order_pk, populate_existing=True)
    if order.status != "pending":
        return order
    order_ref = order.order_id
    await db.commit()  # no transaction held open during network I/O
    result, mismatch, failure = None, False, None
    try:
        result = await shreepay.verify(order_ref)
    except shreepay.ShreePayError as e:
        mismatch = e.code in ("AMOUNT_MISMATCH", "DUPLICATE_TRANSACTION")
        failure = e.code

    # Row lock: concurrent checks (poller + user clicks) serialize here.
    order = await db.get(Order, order_pk, with_for_update=True, populate_existing=True)
    if order.status != "pending":
        await db.commit()
        return order
    order.last_checked_at = now()
    if mismatch:
        order.status = "review"
    elif result and result.get("status") == "VERIFIED" and result.get("verified") is True:
        if result.get("orderId") == order.order_id and result.get("amountPaise") == order.amount_paise:
            await ledger.post(db, f"topup:{order.order_id}", "topup", f"Wallet top-up {order.order_id}",
                              [("cash", 0, -order.amount_paise), ("wallet", order.user_id, order.amount_paise)])
            order.status, order.paid_at = "paid", now()
            db.add(Notification(user_id=order.user_id, message=f"Rs {shreepay.rupees(order.amount_paise)} added to your wallet."))
        else:
            order.status = "review"
            log.error("amount or order mismatch for %s", order.order_id)
    elif result and result.get("status") in ("FAILED", "EXPIRED"):
        order.status = result["status"].lower()
    elif not failure and order.created_at < now() - EXPIRE_AFTER:
        order.status = "expired"  # only after a successful "not paid" answer
    await db.commit()
    return order


async def poll_once() -> None:
    async with SessionLocal() as db:
        ids = list(await db.scalars(
            select(Order.id).where(Order.status == "pending", Order.payment_url.is_not(None),
                                   or_(Order.last_checked_at.is_(None), Order.last_checked_at < now() - timedelta(seconds=30)))
            .order_by(Order.last_checked_at.asc().nulls_first()).limit(8)))
        for pk in ids:
            if not await verify_slot():
                break
            await check_order(db, pk)


async def poller() -> None:
    while True:
        try:
            if await redis.set("shreepay:poller", 1, ex=25, nx=True):  # one worker per tick
                await poll_once()
        except Exception:
            log.exception("payment poll failed")
        await asyncio.sleep(30)
