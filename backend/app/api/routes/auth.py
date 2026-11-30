"""Authentication: first-run setup, login, refresh-token rotation, logout."""
from datetime import timedelta

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser
from app.core.config import settings
from app.core.rate_limit import client_ip, rate_limit
from app.core.security import create_access_token, hash_password, hash_token, new_refresh_token, verify_password
from app.db.base import utcnow
from app.models import User, UserSession
from app.schemas.common import LoginRequest, SetupRequest, SetupStatus, TokenResponse, UserOut
from app.services.audit import audit

router = APIRouter(prefix="/auth", tags=["auth"])
REFRESH_COOKIE = "nexus_refresh"
auth_limit = rate_limit("auth", settings.auth_rate_limit_per_minute)


def _issue(db, user: User, request: Request, response: Response) -> TokenResponse:
    refresh = new_refresh_token()
    db.add(
        UserSession(
            user_id=user.id,
            refresh_token_hash=hash_token(refresh),
            expires_at=utcnow() + timedelta(days=settings.refresh_token_days),
            user_agent=(request.headers.get("user-agent") or "")[:400],
            ip=client_ip(request),
        )
    )
    response.set_cookie(
        REFRESH_COOKIE,
        refresh,
        max_age=settings.refresh_token_days * 86400,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="strict",
        path=f"{settings.api_prefix}/auth",
    )
    return TokenResponse(
        access_token=create_access_token(user.id, user.role),
        expires_in=settings.access_token_minutes * 60,
        user=UserOut.model_validate(user),
    )


@router.get("/setup", response_model=SetupStatus)
def setup_status(db: DB):
    count = db.scalar(select(func.count()).select_from(User))
    return SetupStatus(needs_setup=count == 0)


@router.post("/setup", response_model=TokenResponse, dependencies=[Depends(auth_limit)])
def setup(body: SetupRequest, request: Request, response: Response, db: DB):
    """Creates the first administrator. Disabled once any user exists."""
    if db.scalar(select(func.count()).select_from(User)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Setup already completed")
    user = User(email=body.email.lower(), full_name=body.full_name, hashed_password=hash_password(body.password), role="admin")
    db.add(user)
    db.flush()
    audit(db, "auth.setup", user=user, ip=client_ip(request))
    token = _issue(db, user, request, response)
    db.commit()
    return token


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(auth_limit)])
def login(body: LoginRequest, request: Request, response: Response, db: DB):
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if not user or not verify_password(body.password, user.hashed_password):
        audit(db, "auth.login_failed", actor_type="anonymous", actor_label=body.email.lower(), ip=client_ip(request))
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Account disabled")
    user.last_login_at = utcnow()
    audit(db, "auth.login", user=user, ip=client_ip(request))
    token = _issue(db, user, request, response)
    db.commit()
    return token


@router.post("/refresh", response_model=TokenResponse, dependencies=[Depends(rate_limit("refresh", 60))])
def refresh(request: Request, response: Response, db: DB, nexus_refresh: str | None = Cookie(default=None)):
    """Rotates the refresh token: the presented token is revoked and a new one issued."""
    if not nexus_refresh:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "No session")
    session = db.scalar(select(UserSession).where(UserSession.refresh_token_hash == hash_token(nexus_refresh)))
    if not session or session.revoked_at or session.expires_at < utcnow():
        if session and session.revoked_at:
            # Reuse of a rotated token: revoke every session of this user (possible theft).
            for s in db.scalars(select(UserSession).where(UserSession.user_id == session.user_id, UserSession.revoked_at.is_(None))):
                s.revoked_at = utcnow()
            db.commit()
        response.delete_cookie(REFRESH_COOKIE, path=f"{settings.api_prefix}/auth")
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired")
    user = session.user
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Account disabled")
    session.revoked_at = utcnow()
    token = _issue(db, user, request, response)
    db.commit()
    return token


@router.post("/logout", status_code=204)
def logout(response: Response, db: DB, nexus_refresh: str | None = Cookie(default=None)):
    if nexus_refresh:
        session = db.scalar(select(UserSession).where(UserSession.refresh_token_hash == hash_token(nexus_refresh)))
        if session and not session.revoked_at:
            session.revoked_at = utcnow()
            db.commit()
    response.delete_cookie(REFRESH_COOKIE, path=f"{settings.api_prefix}/auth")
    return Response(status_code=204)


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser):
    return user
