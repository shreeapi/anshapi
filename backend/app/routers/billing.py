import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_db
from ..deps import current_user, hit
from ..models import (Account, Api, LedgerEntry, LedgerTxn, Notification, Order, Plan, Subscription, User,
                      Withdrawal, now)
from ..services import ledger, payments, shreepay
from .catalog import commission_bps

router = APIRouter(prefix="/api", tags=["billing"])
PERIOD = timedelta(days=30)
REFUND_WINDOW = timedelta(days=7)


def order_view(o: Order) -> dict:
    return {"order_id": o.order_id, "amount_paise": o.amount_paise, "status": o.status,
            "payment_url": o.payment_url if o.status == "pending" else None, "created_at": o.created_at}


class TopupBody(BaseModel):
    amount_paise: int


@router.post("/orders", status_code=201)
async def create_order(body: TopupBody, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    s = get_settings()
    if not s.topup_min_paise <= body.amount_paise <= s.topup_max_paise:
        raise HTTPException(422, f"Amount must be between Rs {s.topup_min_paise // 100} and Rs {s.topup_max_paise // 100}.")
    await hit(f"topup:{user.id}", 10, 3600)
    order = Order(user_id=user.id, order_id=f"AA-{user.id}-{secrets.token_hex(8)}", amount_paise=body.amount_paise)
    db.add(order)
    await db.commit()  # record first, so a payment can never exist that we do not know about
    try:
        data = await shreepay.create(order.order_id, order.amount_paise)
        url = str(data.get("paymentUrl", ""))
        if not url.startswith("https://") or data.get("amountPaise") != order.amount_paise:
            raise shreepay.ShreePayError("BAD_RESPONSE")
    except shreepay.ShreePayError:
        order.status = "failed"
        await db.commit()
        raise HTTPException(502, "Payments are temporarily unavailable. No money was taken.")
    order.payment_url = url
    await db.commit()
    return order_view(order)


@router.get("/orders")
async def orders(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(select(Order).where(Order.user_id == user.id).order_by(Order.id.desc()).limit(50))
    return [order_view(o) for o in rows]


@router.post("/orders/{order_id}/check")
async def check(order_id: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    order = await db.scalar(select(Order).where(Order.order_id == order_id, Order.user_id == user.id))
    if not order:
        raise HTTPException(404, "Order not found.")
    if order.status == "pending":
        await hit(f"check:{order.id}", 1, 5)
        await hit(f"checkuser:{user.id}", 5, 60)
        if not await payments.verify_slot(manual=True):
            raise HTTPException(429, "Busy. We will keep checking automatically.", headers={"Retry-After": "60"})
        order = await payments.check_order(db, order.id)
    return order_view(order)


class SubscribeBody(BaseModel):
    plan_id: int
    request_id: str = Field(min_length=8, max_length=40, pattern=r"^[A-Za-z0-9-]+$")


@router.post("/subscriptions")
async def subscribe(body: SubscribeBody, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    plan = await db.get(Plan, body.plan_id)
    if plan:  # a provider cannot withdraw or reroute the API while this purchase is in flight
        await db.execute(select(Api.id).where(Api.id == plan.api_id).with_for_update(read=True))
        await db.refresh(plan)
    api = await db.get(Api, plan.api_id) if plan else None
    if not plan or not plan.active or api.status != "approved" or api.owner.suspended:
        raise HTTPException(404, "Plan not available.")
    if api.owner_id == user.id:
        raise HTTPException(409, "You cannot subscribe to your own API.")
    await db.execute(select(User.id).where(User.id == user.id).with_for_update())  # one purchase at a time
    ref = f"sub:{user.id}:{body.request_id}"
    if await db.scalar(select(LedgerTxn.id).where(LedgerTxn.ref == ref)):
        await db.commit()
        return {"ok": True}
    current = await db.scalar(select(Subscription).where(
        Subscription.user_id == user.id, Subscription.api_id == api.id, Subscription.status == "active"))
    if current and current.plan_id == plan.id and not plan.price_paise:
        raise HTTPException(409, "You are already on this plan.")

    used, period_end = 0, now() + PERIOD
    if not plan.price_paise:
        # Cancelling and re-joining a free plan must not reset its quota.
        last = await db.scalar(select(Subscription).where(
            Subscription.user_id == user.id, Subscription.api_id == api.id, Subscription.price_paise == 0,
            Subscription.period_end > now()).order_by(Subscription.id.desc()).limit(1))
        if last:
            used, period_end = last.used, last.period_end
    txn_id = None
    if plan.price_paise:
        fee = plan.price_paise * await commission_bps(db) // 10_000
        txn_id = await ledger.post(db, ref, "purchase", f"{api.name}: {plan.name} (30 days)", [
            ("wallet", user.id, -plan.price_paise), ("earnings", api.owner_id, plan.price_paise - fee),
            ("revenue", 0, fee)])
        db.add(Notification(user_id=api.owner_id, message=f"New subscription to {api.name} ({plan.name})."))
    if current:
        current.status = "ended"
        await db.flush()
    db.add(Subscription(user_id=user.id, api_id=api.id, plan_id=plan.id, price_paise=plan.price_paise,
                        quota=plan.monthly_quota, rate_per_min=plan.rate_per_min, used=used,
                        period_end=period_end, ledger_txn_id=txn_id))
    await db.commit()
    return {"ok": True}


@router.delete("/subscriptions/{sub_id}")
async def cancel(sub_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    sub = await db.scalar(select(Subscription).where(Subscription.id == sub_id, Subscription.user_id == user.id,
                                                     Subscription.status == "active"))
    if not sub:
        raise HTTPException(404, "Subscription not found.")
    sub.status = "ended"  # no automatic refund; see the refund policy
    await db.commit()
    return {"ok": True}


async def pending_earnings(db: AsyncSession, user_id: int) -> int:
    """Earnings from sales still inside the refund window. They cannot be withdrawn yet."""
    return int(await db.scalar(
        select(func.coalesce(func.sum(LedgerEntry.amount), 0))
        .join(Account, Account.id == LedgerEntry.account_id)
        .join(Subscription, Subscription.ledger_txn_id == LedgerEntry.txn_id)
        .where(Account.kind == "earnings", Account.user_id == user_id, Subscription.status != "refunded",
               Subscription.created_at > now() - REFUND_WINDOW)))


async def statement(db: AsyncSession, user_id: int, kind: str) -> list[dict]:
    rows = await db.execute(
        select(LedgerEntry, LedgerTxn).join(LedgerTxn, LedgerTxn.id == LedgerEntry.txn_id)
        .join(Account, Account.id == LedgerEntry.account_id)
        .where(Account.kind == kind, Account.user_id == user_id).order_by(LedgerEntry.id.desc()).limit(100))
    return [{"id": e.id, "kind": t.kind, "memo": t.memo, "amount_paise": e.amount, "created_at": t.created_at}
            for e, t in rows]


@router.get("/me/invoices")
async def invoices(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    return await statement(db, user.id, "wallet")


@router.get("/me/earnings")
async def earnings(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    ws = await db.scalars(select(Withdrawal).where(Withdrawal.user_id == user.id).order_by(Withdrawal.id.desc()).limit(50))
    pending = await pending_earnings(db, user.id)
    return {"available_paise": max(await ledger.balance(db, "earnings", user.id) - pending, 0),
            "pending_paise": pending,
            "min_withdrawal_paise": get_settings().withdraw_min_paise,
            "commission_bps": await commission_bps(db), "entries": await statement(db, user.id, "earnings"),
            "withdrawals": [{"id": w.id, "amount_paise": w.amount_paise, "upi_id": w.upi_id, "status": w.status,
                             "payable_at": w.payable_at, "utr": w.utr, "note": w.note, "created_at": w.created_at}
                            for w in ws]}


class WithdrawBody(BaseModel):
    amount_paise: int = Field(gt=0)
    upi_id: str = Field(pattern=r"^[A-Za-z0-9._-]{2,64}@[A-Za-z][A-Za-z0-9]{1,32}$")
    password: str = Field(max_length=128)


@router.post("/me/withdrawals", status_code=201)
async def withdraw(body: WithdrawBody, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    from ..security import check_password
    await hit(f"withdraw:{user.id}", 5, 3600)
    u = await db.get(User, user.id)
    if not await check_password(u.password_hash, body.password):
        raise HTTPException(400, "Password is wrong.")
    if body.amount_paise < get_settings().withdraw_min_paise:
        raise HTTPException(422, f"Minimum withdrawal is Rs {get_settings().withdraw_min_paise // 100}.")
    # Lock the earnings account so two requests cannot both spend the same balance.
    acc = await ledger.account_id(db, "earnings", user.id)
    available = await db.scalar(select(Account.balance).where(Account.id == acc).with_for_update())
    if body.amount_paise > available - await pending_earnings(db, user.id):
        raise HTTPException(402, "Amount is more than your available earnings.")
    w = Withdrawal(user_id=user.id, amount_paise=body.amount_paise, upi_id=body.upi_id,
                   payable_at=now() + timedelta(days=7))
    db.add(w)
    await db.flush()
    await ledger.post(db, f"withdraw:{w.id}", "withdrawal", f"Withdrawal #{w.id} requested",
                      [("earnings", user.id, -w.amount_paise), ("payout", 0, w.amount_paise)])
    await db.commit()
    return {"id": w.id, "payable_at": w.payable_at}
