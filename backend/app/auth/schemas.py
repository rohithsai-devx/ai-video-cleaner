"""Sign-up, sign-in and token models."""

from typing import Literal
from uuid import UUID

from pydantic import EmailStr, Field

from app.contracts.enums import MemberRole
from app.contracts.model import ApiModel


class SignUp(ApiModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=256)
    name: str | None = Field(default=None, max_length=200)


class SignIn(ApiModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class Token(ApiModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(ge=1)


class MeUser(ApiModel):
    id: UUID
    email: EmailStr
    name: str | None


class MeWorkspace(ApiModel):
    id: UUID
    name: str
    role: MemberRole


class Me(ApiModel):
    user: MeUser
    workspaces: list[MeWorkspace]
