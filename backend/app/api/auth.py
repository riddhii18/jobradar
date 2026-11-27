from typing import Annotated

from fastapi import APIRouter, Cookie, HTTPException, Request, Response, status

from app.api.deps import DB, CurrentUser
from app.config import get_settings
from app.ratelimit import LoginLimiter
from app.schemas import LoginIn, UserOut
from app.security import SESSION_COOKIE, authenticate, create_session, delete_session

router = APIRouter(prefix="/api/auth", tags=["auth"])

_settings = get_settings()
login_limiter = LoginLimiter(_settings.login_max_failures, _settings.login_window_seconds)


@router.post("/login", response_model=UserOut)
def login(body: LoginIn, request: Request, response: Response, db: DB):
    # Behind Caddy, uvicorn's --proxy-headers turns X-Forwarded-For into request.client.
    ip = request.client.host if request.client else "unknown"
    wait = login_limiter.retry_after(ip)
    if wait:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many failed logins. Try again later.",
            headers={"Retry-After": str(wait)},
        )
    user = authenticate(db, body.email, body.password)
    if user is None:
        login_limiter.record_failure(ip)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong email or password")
    login_limiter.reset(ip)
    settings = get_settings()
    response.set_cookie(
        SESSION_COOKIE,
        create_session(db, user),
        max_age=settings.session_days * 24 * 3600,
        httponly=True,  # JavaScript can't read it, which limits XSS damage
        secure=settings.cookie_secure,  # HTTPS only in production
        samesite="lax",
    )
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    response: Response,
    db: DB,
    token: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
):
    if token:
        delete_session(db, token)
    response.delete_cookie(SESSION_COOKIE)


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser):
    return UserOut(id=user.id, email=user.email, login_required=get_settings().login_required)
