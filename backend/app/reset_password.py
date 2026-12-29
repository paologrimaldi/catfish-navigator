"""Set a new password for an account: python -m app.reset_password you@example.com"""

import getpass
import sys

from sqlalchemy import delete, select

from .auth import hash_password
from .db import SessionLocal, init_db
from .models import LoginSession, User


def reset(email: str, password: str) -> bool:
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email.strip().lower()))
        if not user:
            return False
        user.password_hash = hash_password(password)
        db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))  # sign out everywhere
        db.commit()
        return True


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    init_db()
    new = getpass.getpass("New password: ")
    if len(new) < 8:
        sys.exit("Use at least 8 characters for the password.")
    sys.exit(None if reset(sys.argv[1], new) else "No account with that email.")
