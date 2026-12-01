from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.core import ORM


class JobOut(ORM):
    id: uuid.UUID
    document_id: uuid.UUID
    kind: str
    status: str
    progress: float
    error: str | None
    attempt: int
    cancel_requested: bool
    stage_timings: dict
    warnings: list
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class DocumentOut(ORM):
    id: uuid.UUID
    workspace_id: uuid.UUID
    knowledge_base_id: uuid.UUID
    title: str
    file_name: str
    file_type: str
    mime_type: str
    size_bytes: int
    current_version: int
    status: str
    error: str | None
    page_count: int
    chunk_count: int
    language: str | None
    author: str | None
    doc_created_at: datetime | None
    doc_metadata: dict
    tags: dict
    is_demo: bool
    processing_ms: int | None
    processed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    knowledge_base_name: str | None = None
    progress: float | None = None


class DocumentUpdate(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=400)
    tags: dict[str, str] | None = None


class VersionOut(ORM):
    id: uuid.UUID
    version: int
    file_name: str
    size_bytes: int
    sha256: str
    created_at: datetime


class PageOut(ORM):
    page_number: int
    label: str | None
    text: str
    is_ocr: bool
    ocr_confidence: float | None
    char_count: int
    width: float | None
    height: float | None
    quality: dict


class ChunkOut(ORM):
    id: uuid.UUID
    document_id: uuid.UUID
    parent_id: uuid.UUID | None
    chunk_index: int
    kind: str
    is_retrievable: bool
    content: str
    context: str | None
    section: str | None
    heading_path: list[str]
    page_start: int | None
    page_end: int | None
    token_count: int
    source_type: str
    chunk_metadata: dict


class UploadResult(BaseModel):
    uploaded: list[DocumentOut]
    errors: list[dict]
