from datetime import datetime, timezone

from sqlalchemy import (BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer,
                        String, Text, UniqueConstraint, text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True), dict: JSONB, list: JSONB}


class Row:
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(default=now)


class User(Row, Base):
    __tablename__ = "users"
    username: Mapped[str] = mapped_column(String(30), unique=True)  # stored lowercase
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    avatar: Mapped[str | None] = mapped_column(String(80))
    bio: Mapped[str] = mapped_column(Text, default="")
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    suspended: Mapped[bool] = mapped_column(Boolean, default=False)
    totp_secret: Mapped[str | None] = mapped_column(Text)  # encrypted
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False)


class LoginSession(Row, Base):
    __tablename__ = "sessions"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    ip: Mapped[str] = mapped_column(String(45))
    user_agent: Mapped[str] = mapped_column(String(300))
    last_seen: Mapped[datetime] = mapped_column(default=now)
    expires_at: Mapped[datetime]
    user: Mapped[User] = relationship(lazy="joined")


class Api(Row, Base):
    __tablename__ = "apis"
    __table_args__ = (UniqueConstraint("owner_id", "slug"),
                      CheckConstraint("status in ('draft','pending','approved','rejected','suspended')"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    slug: Mapped[str] = mapped_column(String(50))
    name: Mapped[str] = mapped_column(String(80))
    category: Mapped[str] = mapped_column(String(40), index=True)
    summary: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    docs: Mapped[str] = mapped_column(Text, default="")
    base_url: Mapped[str] = mapped_column(Text)              # private
    secret_headers: Mapped[str | None] = mapped_column(Text)  # private, encrypted JSON
    status: Mapped[str] = mapped_column(String(12), default="draft", index=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)  # bumped on every provider edit
    review_note: Mapped[str] = mapped_column(Text, default="")
    policy_flags: Mapped[list] = mapped_column(default=list)
    verify_token: Mapped[str] = mapped_column(String(64))
    verified_host: Mapped[str | None] = mapped_column(String(253))
    tested_at: Mapped[datetime | None]
    approved_at: Mapped[datetime | None]
    owner: Mapped[User] = relationship(lazy="joined")
    endpoints: Mapped[list["Endpoint"]] = relationship(cascade="all, delete-orphan", lazy="selectin",
                                                       order_by="Endpoint.id")
    plans: Mapped[list["Plan"]] = relationship(lazy="selectin", order_by="Plan.price_paise")


class Endpoint(Row, Base):
    __tablename__ = "endpoints"
    __table_args__ = (UniqueConstraint("api_id", "method", "path"),)
    api_id: Mapped[int] = mapped_column(ForeignKey("apis.id", ondelete="CASCADE"), index=True)
    method: Mapped[str] = mapped_column(String(7))
    path: Mapped[str] = mapped_column(String(300))  # "/users/{id}"
    summary: Mapped[str] = mapped_column(String(200), default="")
    params: Mapped[list] = mapped_column(default=list)
    sample_response: Mapped[str] = mapped_column(Text, default="")
    errors: Mapped[list] = mapped_column(default=list)


class Plan(Row, Base):
    __tablename__ = "plans"
    __table_args__ = (CheckConstraint("price_paise >= 0 and monthly_quota > 0 and rate_per_min > 0"),)
    api_id: Mapped[int] = mapped_column(ForeignKey("apis.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(40))
    price_paise: Mapped[int] = mapped_column(BigInteger)
    monthly_quota: Mapped[int] = mapped_column(Integer)
    rate_per_min: Mapped[int] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Subscription(Row, Base):
    __tablename__ = "subscriptions"
    __table_args__ = (Index("one_active_sub", "user_id", "api_id", unique=True,
                            postgresql_where=text("status = 'active'")),)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    api_id: Mapped[int] = mapped_column(ForeignKey("apis.id"), index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"))
    status: Mapped[str] = mapped_column(String(10), default="active")  # active|ended|refunded
    price_paise: Mapped[int] = mapped_column(BigInteger)   # snapshot at purchase
    quota: Mapped[int] = mapped_column(Integer)
    rate_per_min: Mapped[int] = mapped_column(Integer)
    used: Mapped[int] = mapped_column(Integer, default=0)
    period_end: Mapped[datetime]
    ledger_txn_id: Mapped[int | None] = mapped_column(ForeignKey("ledger_txns.id"))
    api: Mapped[Api] = relationship(lazy="joined")
    plan: Mapped[Plan] = relationship(lazy="joined")


class ApiKey(Row, Base):
    __tablename__ = "api_keys"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    prefix: Mapped[str] = mapped_column(String(16))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    ip_allowlist: Mapped[list] = mapped_column(default=list)
    revoked_at: Mapped[datetime | None]
    last_used_at: Mapped[datetime | None]


class RequestLog(Row, Base):
    __tablename__ = "request_logs"
    __table_args__ = (Index("ix_logs_user_time", "user_id", "created_at"),
                      Index("ix_logs_api_time", "api_id", "created_at"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    api_id: Mapped[int] = mapped_column(ForeignKey("apis.id", ondelete="CASCADE"))
    method: Mapped[str] = mapped_column(String(7))
    path: Mapped[str] = mapped_column(String(300))
    status: Mapped[int] = mapped_column(Integer)
    latency_ms: Mapped[int] = mapped_column(Integer)
    charged: Mapped[bool] = mapped_column(Boolean)


class Account(Row, Base):
    """Ledger account. kind: cash | wallet | earnings | revenue | payout. user_id 0 = platform."""
    __tablename__ = "accounts"
    __table_args__ = (UniqueConstraint("kind", "user_id"),
                      CheckConstraint("kind <> 'wallet' or balance >= 0", name="wallet_non_negative"))
    kind: Mapped[str] = mapped_column(String(10))
    user_id: Mapped[int] = mapped_column(BigInteger, default=0)
    balance: Mapped[int] = mapped_column(BigInteger, default=0)


class LedgerTxn(Row, Base):
    __tablename__ = "ledger_txns"
    ref: Mapped[str] = mapped_column(String(80), unique=True)  # idempotency key
    kind: Mapped[str] = mapped_column(String(20))
    memo: Mapped[str] = mapped_column(String(200))


class LedgerEntry(Row, Base):
    __tablename__ = "ledger_entries"
    txn_id: Mapped[int] = mapped_column(ForeignKey("ledger_txns.id"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    amount: Mapped[int] = mapped_column(BigInteger)  # signed paise; each txn sums to zero


class Order(Row, Base):
    __tablename__ = "orders"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    order_id: Mapped[str] = mapped_column(String(64), unique=True)
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)  # pending|paid|failed|expired|review
    payment_url: Mapped[str | None] = mapped_column(Text)
    last_checked_at: Mapped[datetime | None]
    paid_at: Mapped[datetime | None]


class Withdrawal(Row, Base):
    __tablename__ = "withdrawals"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    upi_id: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(10), default="held")  # held|paid|rejected
    payable_at: Mapped[datetime]
    utr: Mapped[str] = mapped_column(String(60), default="")
    note: Mapped[str] = mapped_column(String(300), default="")


class Review(Row, Base):
    __tablename__ = "reviews"
    __table_args__ = (UniqueConstraint("api_id", "user_id"), CheckConstraint("rating between 1 and 5"))
    api_id: Mapped[int] = mapped_column(ForeignKey("apis.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    rating: Mapped[int] = mapped_column(Integer)
    body: Mapped[str] = mapped_column(String(1000), default="")


class Changelog(Row, Base):
    __tablename__ = "changelogs"
    api_id: Mapped[int] = mapped_column(ForeignKey("apis.id", ondelete="CASCADE"), index=True)
    version: Mapped[str] = mapped_column(String(30))
    body: Mapped[str] = mapped_column(String(2000))


class Report(Row, Base):
    """Abuse reports (api_id set) and contact-form messages (api_id null)."""
    __tablename__ = "reports"
    api_id: Mapped[int | None] = mapped_column(ForeignKey("apis.id", ondelete="CASCADE"))
    email: Mapped[str] = mapped_column(String(254), default="")
    reason: Mapped[str] = mapped_column(String(2000))
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)


class Notification(Row, Base):
    __tablename__ = "notifications"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    message: Mapped[str] = mapped_column(String(300))
    read: Mapped[bool] = mapped_column(Boolean, default=False)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[str] = mapped_column(String(200))


class AuditLog(Row, Base):
    __tablename__ = "audit_logs"
    admin_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(60))
    target: Mapped[str] = mapped_column(String(80))
    detail: Mapped[str] = mapped_column(String(500), default="")
    ip: Mapped[str] = mapped_column(String(45))
