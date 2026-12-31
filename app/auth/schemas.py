from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)


class GenericAcceptedResponse(BaseModel):
    status: Literal["accepted"] = "accepted"


class TokenRequest(BaseModel):
    token: str = Field(min_length=32)


class ResendVerificationRequest(BaseModel):
    email: EmailStr


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str | None = None


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=32)
    new_password: str = Field(min_length=12, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


class MembershipResponse(BaseModel):
    id: UUID
    company_id: UUID
    role: str
    status: str


class UserResponse(BaseModel):
    id: UUID
    email: str
    email_verified: bool
    status: str
    memberships: list[MembershipResponse] = Field(default_factory=list)


class LoginResponse(BaseModel):
    user: UserResponse
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int


class RefreshResponse(BaseModel):
    user: UserResponse
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int


class SessionResponse(BaseModel):
    id: UUID
    family_id: UUID
    created_at: datetime
    last_used_at: datetime
    expires_at: datetime
    current: bool
    revoked: bool


class InviteAcceptRequest(BaseModel):
    token: str = Field(min_length=32)
    password: str | None = Field(default=None, min_length=12, max_length=128)


class SwitchCompanyRequest(BaseModel):
    company_id: UUID
