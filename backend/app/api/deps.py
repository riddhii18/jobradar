from typing import Annotated

from fastapi import Cookie, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.security import SESSION_COOKIE, user_from_token

DB = Annotated[Session, Depends(get_db)]


def current_user(
    db: DB,
    token: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> User:
    """The browser sends the session cookie. The Apple Shortcut can't keep cookies, so it
    sends `Authorization: Bearer <token>` instead (`python -m app.cli create-api-token`)."""
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    user = user_from_token(db, token) if token else None
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not logged in")
    return user


CurrentUser = Annotated[User, Depends(current_user)]
