"""Authentication, password hashing, JWT tokens, and RBAC dependencies."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import bcrypt
import jwt
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.crypto import get_ed25519_public_key_info
from app.db.enums import UserRole
from app.db.models import User
from app.db.session import get_db

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/token")
oauth2_scheme_optional = OAuth2PasswordBearer(tokenUrl="/auth/token", auto_error=False)


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using bcrypt."""
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against its stored bcrypt hash."""
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(user: User) -> tuple[str, int]:
    """Create an HS256 JWT access token embedding user ID and role."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    expires_delta = timedelta(minutes=settings.access_token_expire_minutes)
    expire_at = now + expires_delta

    payload: dict[str, Any] = {
        "sub": str(user.id),
        "email": user.email,
        "role": user.role.value,
        "iat": int(now.timestamp()),
        "exp": int(expire_at.timestamp()),
    }
    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return token, int(expires_delta.total_seconds())


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and validate a JWT access token."""
    settings = get_settings()
    try:
        return jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def get_ed25519_public_key_b64() -> str:
    """Return the active Base64 Ed25519 public key for client offline QR verification."""
    return get_ed25519_public_key_info()["public_key_b64"]


def verify_bot_api_key(x_bot_api_key: Optional[str] = Header(default=None, alias="X-Bot-Api-Key")) -> bool:
    """Check optional inter-service bot API key header against .env configuration."""
    settings = get_settings()
    return bool(
        settings.bot_service_api_key
        and x_bot_api_key
        and x_bot_api_key == settings.bot_service_api_key
    )


def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Resolve the currently authenticated active user from Bearer JWT."""
    payload = decode_access_token(token)
    sub = payload.get("sub")
    if sub is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed authentication token subject.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        user_id = int(sub)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid user identifier in token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account not found or inactive.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_roles(*allowed_roles: UserRole) -> Callable[[User], User]:
    """Build a FastAPI dependency enforcing role membership."""

    def _dependency(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{current_user.role.value}' is not authorized for this action.",
            )
        return current_user

    return _dependency


def get_current_user_or_bot(
    token: Optional[str] = Depends(oauth2_scheme_optional),
    is_bot: bool = Depends(verify_bot_api_key),
    x_bot_user_id: Optional[str] = Header(default=None, alias="X-Bot-User-Id"),
    db: Session = Depends(get_db),
) -> User:
    """Resolve authenticated JWT user OR trusted bot worker via X-Bot-Api-Key."""
    if is_bot:
        if x_bot_user_id:
            try:
                bot_uid = int(x_bot_user_id)
            except (TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="X-Bot-User-Id header must be a valid integer user ID.",
                ) from exc
            acted_user = db.get(User, bot_uid)
            if acted_user is None or not acted_user.is_active:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Impersonated bot user account not found or inactive.",
                )
            return acted_user

        service_user = db.scalar(
            select(User)
            .where(
                User.role.in_([UserRole.MANAGER, UserRole.ADMIN]),
                User.is_active.is_(True),
            )
            .order_by(User.id.asc())
            .limit(1)
        )
        if service_user is not None:
            return service_user

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return get_current_user(token=token, db=db)


def require_roles_or_bot(*allowed_roles: UserRole) -> Callable[[User], User]:
    """Enforce role membership for JWT users and trusted bot workers."""

    def _dependency(current_user: User = Depends(get_current_user_or_bot)) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{current_user.role.value}' is not authorized for this action.",
            )
        return current_user

    return _dependency
