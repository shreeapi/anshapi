"""Double-entry ledger in integer paise. Every transaction sums to zero and is keyed by a unique `ref`,
so posting the same business event twice is a no-op. The caller commits."""
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Account, LedgerEntry, LedgerTxn, now

PLATFORM = 0


async def account_id(db: AsyncSession, kind: str, user_id: int = PLATFORM) -> int:
    await db.execute(insert(Account).values(kind=kind, user_id=user_id, balance=0, created_at=now())
                     .on_conflict_do_nothing(index_elements=["kind", "user_id"]))
    return await db.scalar(select(Account.id).where(Account.kind == kind, Account.user_id == user_id))


async def balance(db: AsyncSession, kind: str, user_id: int = PLATFORM) -> int:
    return await db.scalar(select(Account.balance).where(Account.kind == kind, Account.user_id == user_id)) or 0


async def post(db: AsyncSession, ref: str, kind: str, memo: str,
               lines: list[tuple[str, int, int]]) -> int | None:
    """lines = [(account_kind, user_id, signed_paise)]. Returns None if `ref` was already posted."""
    if sum(a for _, _, a in lines) != 0:
        raise ValueError("unbalanced ledger transaction")
    txn_id = (await db.execute(insert(LedgerTxn).values(ref=ref, kind=kind, memo=memo[:200], created_at=now())
                               .on_conflict_do_nothing(index_elements=["ref"]).returning(LedgerTxn.id))).scalar()
    if txn_id is None:
        return None
    resolved = [(await account_id(db, k, u), a) for k, u, a in lines if a]
    for acc, amount in sorted(resolved):  # fixed lock order prevents deadlocks
        try:
            await db.execute(update(Account).where(Account.id == acc).values(balance=Account.balance + amount))
        except IntegrityError:
            await db.rollback()
            raise HTTPException(402, "Not enough wallet balance.")
        db.add(LedgerEntry(txn_id=txn_id, account_id=acc, amount=amount))
    return txn_id
