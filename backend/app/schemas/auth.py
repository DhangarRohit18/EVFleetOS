"""Authentication and user schemas."""

from typing import Optional

from pydantic import BaseModel, ConfigDict, EmailStr

from app.db.enums import UserRole


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: EmailStr
    role: UserRole
    phone: Optional[str] = None
    whatsapp_jid: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    is_active: bool


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut
    ed25519_public_key: str
    ed25519_key_status: str
