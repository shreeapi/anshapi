"""python -m app.cli make-admin <username>"""
import asyncio
import sys

from sqlalchemy import select

from .db import SessionLocal
from .models import User


async def make_admin(username: str) -> None:
    async with SessionLocal() as db:
        user = await db.scalar(select(User).where(User.username == username.lower(), User.email_verified))
        if not user:
            sys.exit("No verified user with that username. Sign up on the site first.")
        user.is_admin = True
        await db.commit()
        print(f"{user.username} is now an admin. Turn on two-factor sign-in before opening the admin panel.")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "make-admin":
        sys.exit(__doc__)
    asyncio.run(make_admin(sys.argv[2]))
