from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..deps import admin_user, audit
from ..models import (Account, Api, AuditLog, LedgerEntry, LoginSession, Notification, Order, Report,
                      Setting, Subscription, User, Withdrawal, now)
from ..services import ledger, payments
from ..services.shreepay import rupees
from .catalog import commission_bps
from .provider import owner_view

router = APIRouter(prefix="/api/admin", tags=["admin"])


def notify(db, user_id: int, message: str):
    db.add(Notification(user_id=user_id, message=message[:300]))


@router.get("/stats")
async def stats(admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    async def count(model, *where):
        return await db.scalar(select(func.count()).select_from(model).where(*where))
    return {"users": await count(User), "live_apis": await count(Api, Api.status == "approved"),
            "pending_apis": await count(Api, Api.status == "pending"),
            "pending_orders": await count(Order, Order.status == "pending"),
            "orders_in_review": await count(Order, Order.status == "review"),
            "held_withdrawals": await count(Withdrawal, Withdrawal.status == "held"),
            "open_reports": await count(Report, Report.resolved.is_(False)),
            "revenue_paise": await ledger.balance(db, "revenue"),
            "commission_bps": await commission_bps(db),
            "ledger_imbalance_paise": int(await db.scalar(select(func.coalesce(func.sum(LedgerEntry.amount), 0))))}


@router.get("/users")
async def users(q: str = "", admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    query = select(User).order_by(User.id.desc()).limit(100)
    if q:
        query = query.where(User.username.contains(q.lower(), autoescape=True) | User.email.contains(q.lower(), autoescape=True))
    rows = list(await db.scalars(query))
    wallets = dict((await db.execute(select(Account.user_id, Account.balance).where(
        Account.kind == "wallet", Account.user_id.in_([u.id for u in rows])))).all())
    return [{"id": u.id, "username": u.username, "email": u.email, "verified": u.email_verified,
             "suspended": u.suspended, "is_admin": u.is_admin, "wallet_paise": wallets.get(u.id, 0),
             "created_at": u.created_at} for u in rows]


class Note(BaseModel):
    note: str = Field("", max_length=300)
    revision: int | None = None


@router.post("/users/{user_id}/{action}")
async def user_action(user_id: int, action: str, request: Request, body: Note, admin: User = Depends(admin_user),
                      db: AsyncSession = Depends(get_db)):
    user = await db.get(User, user_id)
    if not user or action not in ("suspend", "unsuspend"):
        raise HTTPException(404, "Not found.")
    if user.is_admin:
        raise HTTPException(409, "Admin accounts cannot be suspended here.")
    user.suspended = action == "suspend"
    if user.suspended:
        await db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    audit(db, request, admin, f"user.{action}", f"user:{user.id}", body.note)
    await db.commit()
    return {"ok": True}


class RefundWallet(BaseModel):
    amount_paise: int = Field(gt=0)
    reference: str = Field(min_length=6, max_length=40)  # bank UTR of the refund you already sent


@router.post("/users/{user_id}/wallet-refund", status_code=201)
async def wallet_refund(user_id: int, body: RefundWallet, request: Request, admin: User = Depends(admin_user),
                        db: AsyncSession = Depends(get_db)):
    if not await db.get(User, user_id):
        raise HTTPException(404, "User not found.")
    posted = await ledger.post(db, f"walletrefund:{body.reference}", "wallet_refund",
                               f"Refund to bank, ref {body.reference}",
                               [("wallet", user_id, -body.amount_paise), ("cash", 0, body.amount_paise)])
    if posted is None:
        raise HTTPException(409, "That reference has already been recorded.")
    notify(db, user_id, f"Rs {rupees(body.amount_paise)} refunded to your bank. Ref {body.reference}.")
    audit(db, request, admin, "wallet.refund", f"user:{user_id}", f"{body.amount_paise} {body.reference}")
    await db.commit()
    return {"ok": True}


@router.get("/apis")
async def apis(status: str = "pending", admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(select(Api).where(Api.status == status).order_by(Api.id).limit(100))
    return [{**owner_view(a), "provider": a.owner.username} for a in rows]


@router.post("/apis/{api_id}/{action}")
async def api_action(api_id: int, action: str, request: Request, body: Note, admin: User = Depends(admin_user),
                     db: AsyncSession = Depends(get_db)):
    await db.execute(select(Api.id).where(Api.id == api_id).with_for_update())
    api = await db.get(Api, api_id)
    allowed = {"approve": ("pending",), "reject": ("pending",), "suspend": ("approved", "pending", "draft"),
               "restore": ("suspended",)}
    if not api or action not in allowed:
        raise HTTPException(404, "Not found.")
    if api.status not in allowed[action]:
        raise HTTPException(409, f"Cannot {action} an API that is {api.status}.")
    if action == "approve" and body.revision != api.revision:
        raise HTTPException(409, "The provider changed this API. Reload and review it again.")
    if action in ("reject", "suspend") and not body.note.strip():
        raise HTTPException(422, "Give the provider a reason.")
    api.status = {"approve": "approved", "reject": "rejected", "suspend": "suspended", "restore": "draft"}[action]
    api.review_note = body.note
    if action == "approve":
        api.approved_at = api.approved_at or now()
    notify(db, api.owner_id, f"{api.name}: {api.status}. {body.note}")
    audit(db, request, admin, f"api.{action}", f"api:{api.id}", body.note)
    await db.commit()
    return {"ok": True}


@router.get("/orders")
async def orders(status: str = "", admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    query = select(Order, User.username).join(User, User.id == Order.user_id).order_by(Order.id.desc()).limit(100)
    if status:
        query = query.where(Order.status == status)
    return [{"id": o.id, "order_id": o.order_id, "username": u, "amount_paise": o.amount_paise, "status": o.status,
             "created_at": o.created_at} for o, u in await db.execute(query)]


@router.post("/orders/{order_pk}/recheck")
async def recheck(order_pk: int, request: Request, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    order = await db.get(Order, order_pk)
    if not order or order.status == "paid":
        raise HTTPException(409, "Nothing to recheck.")
    if not await payments.verify_slot(manual=True):
        raise HTTPException(429, "Verify limit reached. Try again in a minute.")
    order.status = "pending"
    audit(db, request, admin, "order.recheck", f"order:{order.id}")
    await db.commit()
    return {"status": (await payments.check_order(db, order_pk)).status}


@router.get("/subscriptions")
async def subs(q: str = "", admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    query = (select(Subscription, User.username).join(User, User.id == Subscription.user_id)
             .where(Subscription.price_paise > 0).order_by(Subscription.id.desc()).limit(100))
    if q:
        query = query.where(User.username == q.lower())
    return [{"id": s.id, "username": u, "api": s.api.name, "price_paise": s.price_paise, "status": s.status,
             "used": s.used, "created_at": s.created_at} for s, u in await db.execute(query)]


@router.post("/subscriptions/{sub_id}/refund")
async def refund(sub_id: int, request: Request, body: Note, admin: User = Depends(admin_user),
                 db: AsyncSession = Depends(get_db)):
    sub = await db.get(Subscription, sub_id, with_for_update={"of": Subscription})
    if not sub or not sub.ledger_txn_id:
        raise HTTPException(404, "No paid purchase to refund.")
    # Reverse the original entries exactly, so a later commission change cannot skew the refund.
    rows = await db.execute(select(Account.kind, Account.user_id, LedgerEntry.amount)
                            .join(Account, Account.id == LedgerEntry.account_id)
                            .where(LedgerEntry.txn_id == sub.ledger_txn_id))
    posted = await ledger.post(db, f"refund:{sub.id}", "refund", f"Refund: {sub.api.name}",
                               [(k, u, -a) for k, u, a in rows])
    if posted is None:
        raise HTTPException(409, "Already refunded.")
    sub.status = "refunded"
    # If the provider had already asked for this money, pull back held withdrawals until covered.
    provider_id = sub.api.owner_id
    acc = await ledger.account_id(db, "earnings", provider_id)
    owed = await db.scalar(select(Account.balance).where(Account.id == acc).with_for_update())
    held = await db.scalars(select(Withdrawal).where(Withdrawal.user_id == provider_id, Withdrawal.status == "held")
                            .order_by(Withdrawal.id.desc()).with_for_update())
    for w in held:
        if owed >= 0:
            break
        w.status, w.note = "rejected", "Cancelled because a sale was refunded."
        await ledger.post(db, f"withdraw:{w.id}:rejected", "withdrawal_rejected", f"Withdrawal #{w.id} cancelled",
                          [("payout", 0, -w.amount_paise), ("earnings", provider_id, w.amount_paise)])
        owed += w.amount_paise
        notify(db, provider_id, f"Withdrawal of Rs {rupees(w.amount_paise)} cancelled: a sale was refunded.")
    notify(db, sub.user_id, f"Rs {rupees(sub.price_paise)} for {sub.api.name} was refunded to your wallet.")
    audit(db, request, admin, "subscription.refund", f"sub:{sub.id}", body.note)
    await db.commit()
    return {"ok": True}


class Commission(BaseModel):
    commission_bps: int = Field(ge=0, le=5000)


@router.put("/commission")
async def commission(body: Commission, request: Request, admin: User = Depends(admin_user),
                     db: AsyncSession = Depends(get_db)):
    await db.merge(Setting(key="commission_bps", value=str(body.commission_bps)))
    audit(db, request, admin, "commission.set", "settings", str(body.commission_bps))
    await db.commit()
    return {"ok": True}


@router.get("/withdrawals")
async def withdrawals(admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    rows = await db.execute(select(Withdrawal, User.username, User.suspended).join(User, User.id == Withdrawal.user_id)
                            .order_by((Withdrawal.status != "held"), Withdrawal.id).limit(200))
    return [{"id": w.id, "username": u, "amount_paise": w.amount_paise, "upi_id": w.upi_id, "status": w.status,
             "payable_at": w.payable_at, "payable": w.status == "held" and w.payable_at <= now() and not suspended,
             "suspended": suspended, "utr": w.utr}
            for w, u, suspended in rows]


class Settle(BaseModel):
    utr: str = Field("", max_length=60)
    note: str = Field("", max_length=300)


@router.post("/withdrawals/{wid}/{action}")
async def settle(wid: int, action: str, body: Settle, request: Request, admin: User = Depends(admin_user),
                 db: AsyncSession = Depends(get_db)):
    w = await db.get(Withdrawal, wid, with_for_update=True)
    if not w or action not in ("paid", "reject"):
        raise HTTPException(404, "Not found.")
    if w.status != "held":
        raise HTTPException(409, f"Already {w.status}.")
    if action == "paid":
        owner = await db.get(User, w.user_id)
        if owner.suspended:
            raise HTTPException(409, "This provider is suspended. Do not pay them.")
        acc = await ledger.account_id(db, "earnings", w.user_id)
        if await db.scalar(select(Account.balance).where(Account.id == acc).with_for_update()) < 0:
            raise HTTPException(409, "Refunds exceed this provider's earnings. Reject the withdrawal.")
        if w.payable_at > now():
            raise HTTPException(409, "The 7-day hold has not ended.")
        if len(body.utr.strip()) < 6:
            raise HTTPException(422, "Enter the bank UTR for the transfer you made.")
        w.status, w.utr, target = "paid", body.utr.strip(), ("cash", 0)
    else:
        if not body.note.strip():
            raise HTTPException(422, "Give a reason.")
        w.status, target = "rejected", ("earnings", w.user_id)
    w.note = body.note
    await ledger.post(db, f"withdraw:{w.id}:{w.status}", f"withdrawal_{w.status}", f"Withdrawal #{w.id} {w.status}",
                      [("payout", 0, -w.amount_paise), (*target, w.amount_paise)])
    notify(db, w.user_id, f"Withdrawal of Rs {rupees(w.amount_paise)} {w.status}. {w.utr or w.note}")
    audit(db, request, admin, f"withdrawal.{action}", f"withdrawal:{w.id}", body.utr or body.note)
    await db.commit()
    return {"ok": True}


@router.get("/reports")
async def reports(admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    rows = await db.execute(select(Report, Api.name).outerjoin(Api, Api.id == Report.api_id)
                            .order_by(Report.resolved, Report.id.desc()).limit(200))
    return [{"id": r.id, "api_id": r.api_id, "api": n, "email": r.email, "reason": r.reason,
             "resolved": r.resolved, "created_at": r.created_at} for r, n in rows]


@router.post("/reports/{rid}/resolve")
async def resolve(rid: int, request: Request, body: Note, admin: User = Depends(admin_user),
                  db: AsyncSession = Depends(get_db)):
    r = await db.get(Report, rid)
    if not r:
        raise HTTPException(404, "Not found.")
    r.resolved = True
    audit(db, request, admin, "report.resolve", f"report:{r.id}", body.note)
    await db.commit()
    return {"ok": True}


@router.get("/audit")
async def audit_log(admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    rows = await db.execute(select(AuditLog, User.username).join(User, User.id == AuditLog.admin_id)
                            .order_by(AuditLog.id.desc()).limit(200))
    return [{"id": a.id, "admin": u, "action": a.action, "target": a.target, "detail": a.detail, "ip": a.ip,
             "created_at": a.created_at} for a, u in rows]
