"""Set an owner's ACOS password from the command line.

For moving from serverless mode (where owners sign in with Supabase Auth and their ACOS account has a random
password) to a server, or for a forgotten password. Run it where DATABASE_URL (and DATABASE_SCHEMA) point at the
database:

    python -m app.set_password owner@example.com

It asks for the new password twice. Pass ``--stdin`` to read it from standard input instead.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys

from sqlalchemy import func, select

from app.db import Scope, dispose_engine, new_session
from app.models import User
from app.security import hash_password

MIN_LENGTH = 10  # the same rule as registration (app.schemas)


async def set_password(email: str, password: str) -> bool:
    """Set the password of the user with this email. Returns False when there is no such user."""
    async with new_session(Scope(system=True)) as session, session.begin():
        user = await session.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
        if user is None:
            return False
        user.password_hash = hash_password(password)
        return True


async def _run(email: str, password: str) -> bool:
    try:
        return await set_password(email, password)
    finally:
        await dispose_engine()


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\n")
    first = getpass.getpass("New password: ")
    if getpass.getpass("Again: ") != first:
        raise SystemExit("The passwords do not match.")
    return first


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Set an ACOS owner's password.")
    parser.add_argument("email")
    parser.add_argument("--stdin", action="store_true", help="read the password from standard input")
    args = parser.parse_args(argv)
    password = _read_password(args.stdin)
    if not MIN_LENGTH <= len(password) <= 200:
        raise SystemExit(f"Use {MIN_LENGTH} to 200 characters.")
    if not asyncio.run(_run(args.email, password)):
        raise SystemExit(f"No ACOS account uses {args.email}.")
    print(f"Password set for {args.email}. Sign in with it on the server's dashboard.")


if __name__ == "__main__":
    main()
