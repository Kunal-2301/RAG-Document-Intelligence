from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.ai.config import AnswerStyle, RetrievalConfig, SearchFilters
from app.schemas.core import ORM


class ConversationIn(BaseModel):
    workspace_id: uuid.UUID
    knowledge_base_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)
    title: str | None = Field(None, max_length=200)
    answer_style: AnswerStyle = "detailed"


class ConversationUpdate(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=200)
    knowledge_base_ids: list[uuid.UUID] | None = Field(None, max_length=20)
    document_ids: list[uuid.UUID] | None = Field(None, max_length=100)
    answer_style: AnswerStyle | None = None


class ConversationOut(ORM):
    id: uuid.UUID
    workspace_id: uuid.UUID
    title: str
    knowledge_base_ids: list[uuid.UUID]
    document_ids: list[uuid.UUID]
    answer_style: str
    created_at: datetime
    updated_at: datetime
    message_count: int | None = None


class AskIn(BaseModel):
    content: str = Field(min_length=1, max_length=8000)
    answer_style: AnswerStyle | None = None
    retrieval: dict | None = None  # partial RetrievalConfig override (validated)
    generation: dict | None = None


class SearchIn(BaseModel):
    workspace_id: uuid.UUID
    query: str = Field(min_length=1, max_length=1000)
    knowledge_base_ids: list[uuid.UUID] = Field(default_factory=list)
    method: Literal["hybrid", "dense", "sparse"] = "hybrid"
    rerank: bool = True
    top_k: int = Field(10, ge=1, le=50)
    filters: SearchFilters = Field(default_factory=SearchFilters)


class RetrievalTestIn(BaseModel):
    workspace_id: uuid.UUID
    query: str = Field(min_length=1, max_length=2000)
    knowledge_base_ids: list[uuid.UUID] = Field(default_factory=list)
    document_ids: list[uuid.UUID] = Field(default_factory=list)
    retrieval: RetrievalConfig = Field(default_factory=RetrievalConfig)
    filters: SearchFilters = Field(default_factory=SearchFilters)
