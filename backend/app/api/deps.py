import secrets
from typing import Annotated

from fastapi import Cookie, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import User
from app.security import SESSION_COOKIE, hash_password, user_from_token

DB = Annotated[Session, Depends(get_db)]

LOCAL_USER_EMAIL = "me@localhost"


def local_user(db: Session) -> User:
    """Laptop mode: the single owner. Uses the first existing user, or creates one whose
    password is random and never shown (nobody can log in with it; there's no login)."""
    user = db.scalar(select(User).order_by(User.id).limit(1))
    if user is None:
        user = User(email=LOCAL_USER_EMAIL, password_hash=hash_password(secrets.token_urlsafe(32)))
        db.add(user)
        db.commit()
    return user


def current_user(
    db: DB,
    token: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> User:
    """Laptop mode (LOGIN_REQUIRED=false): always the local owner.

    Otherwise the browser sends the session cookie. The Apple Shortcut can't keep cookies, so
    it sends `Authorization: Bearer <token>` instead (`python -m app.cli create-api-token`)."""
    if not get_settings().login_required:
        return local_user(db)
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    user = user_from_token(db, token) if token else None
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not logged in")
    return user


CurrentUser = Annotated[User, Depends(current_user)]
