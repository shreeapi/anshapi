from datetime import timedelta

from app.models import Api, Endpoint, Plan, Subscription, User, now
from app.routers.account import make_key
from app.security import encrypt

BASE = "https://api.secretcorp.com/v2"


async def make_api(db, *, quota=100, rate=1000, price=0, buyer_name="buyer", provider_name="maker"):
    provider = User(username=provider_name, email=f"{provider_name}@gmail.com", password_hash="x", email_verified=True)
    buyer = User(username=buyer_name, email=f"{buyer_name}@gmail.com", password_hash="x", email_verified=True)
    db.add_all([provider, buyer])
    await db.flush()
    api = Api(owner_id=provider.id, slug="quotes", name="Quotes", category="Data", summary="Daily quotes",
              base_url=BASE, secret_headers=encrypt({"Authorization": "Bearer super-secret-upstream"}),
              status="approved", verify_token="t", verified_host="api.secretcorp.com", approved_at=now(),
              endpoints=[Endpoint(method="GET", path="/quote/{id}"), Endpoint(method="GET", path="/random")])
    db.add(api)
    await db.flush()
    plan = Plan(api_id=api.id, name="Basic", price_paise=price, monthly_quota=quota, rate_per_min=rate)
    db.add(plan)
    await db.flush()
    sub = Subscription(user_id=buyer.id, api_id=api.id, plan_id=plan.id, price_paise=price, quota=quota,
                       rate_per_min=rate, period_end=now() + timedelta(days=30))
    key, raw = make_key(buyer.id, "test", [])
    db.add_all([sub, key])
    await db.commit()
    return {"provider": provider, "buyer": buyer, "api": api, "plan": plan, "sub": sub, "key": raw, "key_row": key}
