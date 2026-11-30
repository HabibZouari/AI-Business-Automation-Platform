import uuid

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import func, select

from app.api.deps import DB, Admin
from app.core.rate_limit import client_ip
from app.core.security import hash_password
from app.db.base import utcnow
from app.models import User, UserSession
from app.schemas.common import UserCreate, UserOut, UserUpdate
from app.services.audit import audit

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=list[UserOut])
def list_users(db: DB, _: Admin):
    return db.scalars(select(User).order_by(User.created_at)).all()


@router.post("", response_model=UserOut, status_code=201)
def create_user(body: UserCreate, request: Request, db: DB, admin: Admin):
    if db.scalar(select(User).where(User.email == body.email.lower())):
        raise HTTPException(status.HTTP_409_CONFLICT, "A user with this email already exists")
    user = User(email=body.email.lower(), full_name=body.full_name, hashed_password=hash_password(body.password), role=body.role)
    db.add(user)
    db.flush()
    audit(db, "user.create", user=admin, resource_type="user", resource_id=user.id, details={"email": user.email, "role": user.role}, ip=client_ip(request))
    db.commit()
    return user


@router.patch("/{user_id}", response_model=UserOut)
def update_user(user_id: uuid.UUID, body: UserUpdate, request: Request, db: DB, admin: Admin):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    changes = body.model_dump(exclude_unset=True)
    demoting_admin = user.role == "admin" and (changes.get("role", "admin") != "admin" or changes.get("is_active") is False)
    if demoting_admin:
        admins = db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True)))
        if admins <= 1:
            raise HTTPException(400, "Cannot remove the last active administrator")
    if "password" in changes:
        user.hashed_password = hash_password(changes.pop("password"))
        # Revoke sessions when the password changes.
        for s in db.scalars(select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))):
            s.revoked_at = utcnow()
    for key, value in changes.items():
        setattr(user, key, value)
    audit(db, "user.update", user=admin, resource_type="user", resource_id=user.id, details={k: v for k, v in changes.items()}, ip=client_ip(request))
    db.commit()
    return user


@router.delete("/{user_id}", status_code=204)
def deactivate_user(user_id: uuid.UUID, request: Request, db: DB, admin: Admin):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    if user.id == admin.id:
        raise HTTPException(400, "You cannot deactivate yourself")
    user.is_active = False
    for s in db.scalars(select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))):
        s.revoked_at = utcnow()
    audit(db, "user.deactivate", user=admin, resource_type="user", resource_id=user.id, ip=client_ip(request))
    db.commit()
