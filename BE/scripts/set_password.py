"""Set (or reset) a user's sign-in password. Seeded users, including the platform admin, have none until you
set one; users who sign up choose their own.

  uv run python scripts/set_password.py platform.admin        # prompts for the password (not echoed)
  make set-password U=platform.admin

Setting a password signs that user out of every session.
"""

from __future__ import annotations

import asyncio
import getpass
import sys

from retail_insights_copilot.accounts.repository import AccountError, AccountRepository
from retail_insights_copilot.db import open_pool


async def main(username: str) -> int:
    pw = getpass.getpass(f"New password for {username}: ")
    if pw != getpass.getpass("Repeat it: "):
        print("The passwords don't match.")
        return 1
    pool = await open_pool("admin", "set-password", max_size=2)
    try:
        await AccountRepository(pool).set_password(username, pw)
    except AccountError as e:
        print(e.message)
        return 1
    finally:
        await pool.close()
    print(f"Password set. {username} can sign in with it now.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(asyncio.run(main(sys.argv[1])))
