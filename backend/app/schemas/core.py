from __future__ import annotations

import uuid
from datetime import datetime
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.ai.config import ChunkingConfig, RetrievalConfig

T = TypeVar("T")


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    page_size: int


class Msg(BaseModel):
    message: str


# ---------- auth ----------
class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    full_name: str = Field("", max_length=200)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class TokenOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105
    expires_in: int


class UserOut(ORM):
    id: uuid.UUID
    email: str
    full_name: str
    email_verified: bool = False
    preferences: dict
    created_at: datetime


class ProfileUpdate(BaseModel):
    full_name: str | None = Field(None, max_length=200)
    preferences: dict | None = None


class PasswordChangeIn(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


class ForgotPasswordIn(BaseModel):
    email: EmailStr


class ResetPasswordIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    new_password: str = Field(max_length=256)


class VerifyEmailIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class SessionOut(ORM):
    id: uuid.UUID
    user_agent: str | None
    ip_address: str | None
    created_at: datetime
    last_used_at: datetime
    expires_at: datetime
    current: bool = False


# ---------- workspaces ----------
class WorkspaceIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field("", max_length=2000)


class WorkspaceUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    description: str | None = Field(None, max_length=2000)
    settings: dict | None = None
    retention_days: int | None = Field(None, ge=1, le=3650)


class WorkspaceOut(ORM):
    id: uuid.UUID
    name: str
    description: str
    is_personal: bool
    settings: dict
    retention_days: int | None
    role: str | None = None
    created_at: datetime


class MemberIn(BaseModel):
    email: EmailStr
    role: Literal["admin", "member", "viewer"] = "member"


class MemberUpdate(BaseModel):
    role: Literal["admin", "member", "viewer"]


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str
    role: str
    created_at: datetime


# ---------- knowledge bases ----------
class KnowledgeBaseIn(BaseModel):
    workspace_id: uuid.UUID
    name: str = Field(min_length=1, max_length=160)
    description: str = Field("", max_length=4000)
    instructions: str = Field("", max_length=8000)
    chunking_config: ChunkingConfig = Field(default_factory=ChunkingConfig)
    retrieval_config: RetrievalConfig = Field(default_factory=RetrievalConfig)


class KnowledgeBaseUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=160)
    description: str | None = Field(None, max_length=4000)
    instructions: str | None = Field(None, max_length=8000)
    status: Literal["active", "archived"] | None = None
    chunking_config: ChunkingConfig | None = None
    retrieval_config: RetrievalConfig | None = None


class KnowledgeBaseStats(BaseModel):
    document_count: int = 0
    completed_count: int = 0
    failed_count: int = 0
    processing_count: int = 0
    chunk_count: int = 0
    page_count: int = 0
    total_bytes: int = 0


class KnowledgeBaseOut(ORM):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    description: str
    instructions: str
    status: str
    is_demo: bool
    embedding_provider: str
    embedding_model: str
    embedding_dim: int
    chunking_config: dict
    retrieval_config: dict
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    stats: KnowledgeBaseStats | None = None
    notice: str | None = None
