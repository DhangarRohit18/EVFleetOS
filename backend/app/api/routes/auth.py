"""Authentication endpoints (/auth/login, /auth/token, /auth/me)."""

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    get_current_user,
    get_ed25519_public_key_b64,
    verify_password,
)
from app.db.enums import UserRole
from app.db.models import User
from app.db.session import get_db
from app.schemas.auth import LoginRequest, LoginResponse, UserOut

router = APIRouter(prefix="/auth", tags=["Auth"])


def _authenticate_user(db: Session, email: str, password: str) -> User:
    normalized = email.strip().lower()
    user = db.scalar(select(User).where(User.email == normalized))
    if user is None or not verify_password(password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is disabled.",
        )
    return user


@router.post(
    "/login",
    response_model=LoginResponse,
    summary="Authenticate user and return JWT + role + Ed25519 public key",
)
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> LoginResponse:
    user = _authenticate_user(db, payload.email, payload.password)
    access_token, expires_in = create_access_token(user)

    return LoginResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=UserOut.model_validate(user),
        ed25519_public_key=get_ed25519_public_key_b64(),
        ed25519_key_status="configured",
    )


@router.post(
    "/token",
    summary="OAuth2 password flow token endpoint for Swagger UI Authorize",
)
def oauth2_token(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    user = _authenticate_user(db, form_data.username, form_data.password)
    access_token, _ = create_access_token(user)
    return {"access_token": access_token, "token_type": "bearer"}


@router.post(
    "/extension-manager-session",
    response_model=LoginResponse,
    summary="Issue short-lived Fleet Manager JWT for Chrome extension without credential prompt (dev/demo only)",
)
def extension_manager_session(db: Session = Depends(get_db)) -> LoginResponse:
    settings = get_settings()
    if not settings.allow_extension_auto_manager or settings.app_env.lower() == "production":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Extension auto-manager session is disabled in production.",
        )
    manager = db.scalar(
        select(User)
        .where(User.role == UserRole.MANAGER, User.is_active.is_(True))
        .order_by(User.id.asc())
    )
    if manager is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active Fleet Manager account found in database.",
        )
    access_token, expires_in = create_access_token(manager)
    return LoginResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=UserOut.model_validate(manager),
        ed25519_public_key=get_ed25519_public_key_b64(),
        ed25519_key_status="configured",
    )


@router.get("/me", response_model=UserOut, summary="Get current authenticated user")
def read_current_user(current_user: User = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(current_user)
