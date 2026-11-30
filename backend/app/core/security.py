"""Password hashing, JWT tokens, secret encryption and webhook signature checks."""
import base64
import hashlib
import hmac
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings

_hasher = PasswordHasher()

ROLE_ORDER = {"viewer": 0, "operator": 1, "manager": 2, "admin": 3}


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _hasher.verify(hashed, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_access_token(user_id: uuid.UUID, role: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "role": role,
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.access_token_minutes)).timestamp()),
        "jti": secrets.token_hex(8),
    }
    return jwt.encode(payload, settings.secret_key, algorithm="HS256")


def decode_access_token(token: str) -> Optional[dict[str, Any]]:
    try:
        data = jwt.decode(token, settings.secret_key, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    if data.get("type") != "access":
        return None
    return data


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def role_at_least(role: str, minimum: str) -> bool:
    return ROLE_ORDER.get(role, -1) >= ROLE_ORDER[minimum]


# --- secret encryption -----------------------------------------------------------------

def _fernet() -> Fernet:
    key = settings.encryption_key
    if not key:
        # Derive a stable key from the secret key so development works out of the box.
        # Production deployments must set NEXUS_ENCRYPTION_KEY explicitly.
        digest = hashlib.sha256(("nexus-enc:" + settings.secret_key).encode()).digest()
        key = base64.urlsafe_b64encode(digest).decode()
    return Fernet(key.encode() if isinstance(key, str) else key)


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt_secret(token: str) -> Optional[str]:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except (InvalidToken, ValueError):
        return None


# --- webhook authentication -------------------------------------------------------------

def verify_webhook_request(headers: dict[str, str], body: bytes, secret: str, max_skew: int = 300) -> bool:
    """Accept either a shared-secret header or an HMAC-SHA256 signature over the body."""
    lowered = {k.lower(): v for k, v in headers.items()}
    provided = lowered.get("x-nexus-webhook-secret")
    if provided:
        return hmac.compare_digest(provided.encode(), secret.encode())
    signature = lowered.get("x-nexus-signature", "")
    timestamp = lowered.get("x-nexus-timestamp", "")
    if not signature.startswith("sha256=") or not timestamp.isdigit():
        return False
    if abs(time.time() - int(timestamp)) > max_skew:
        return False
    expected = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature[7:], expected)


def sign_payload(body: bytes, secret: str) -> dict[str, str]:
    ts = str(int(time.time()))
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return {"X-Nexus-Timestamp": ts, "X-Nexus-Signature": f"sha256={sig}"}
