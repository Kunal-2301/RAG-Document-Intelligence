"""Typed RAG configuration. Stored as JSONB on knowledge bases / experiment configs / eval runs and
always validated through these models (unknown keys rejected, ranges enforced)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

AnswerStyle = Literal["concise", "detailed", "executive", "technical", "academic", "bullets", "json"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChunkingConfig(_Strict):
    strategy: Literal["structure", "recursive", "semantic", "parent_child"] = "structure"
    chunk_size: int = Field(350, ge=64, le=2000, description="Target tokens per (child) chunk")
    chunk_overlap: int = Field(50, ge=0, le=500)
    parent_chunk_size: int = Field(1200, ge=256, le=6000, description="Tokens per parent chunk")
    semantic_breakpoint_percentile: float = Field(90, ge=50, le=99)
    min_chunk_tokens: int = Field(20, ge=1, le=500)
    table_aware: bool = True
    contextual_retrieval: bool = Field(False, description="LLM-generated situating context per chunk")

    @model_validator(mode="after")
    def _overlap_lt_size(self) -> ChunkingConfig:
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be smaller than chunk_size")
        return self


class RetrievalConfig(_Strict):
    method: Literal["hybrid", "dense", "sparse"] = "hybrid"
    top_k: int = Field(6, ge=1, le=30, description="Chunks passed to generation")
    candidate_k: int = Field(30, ge=5, le=200, description="Candidates per retriever")
    dense_weight: float = Field(1.0, ge=0, le=5)
    sparse_weight: float = Field(1.0, ge=0, le=5)
    rrf_k: int = Field(60, ge=1, le=200)
    rerank: bool = True
    rerank_top_n: int = Field(25, ge=1, le=100)
    use_mmr: bool = True
    mmr_lambda: float = Field(0.75, ge=0, le=1)
    query_rewrite: bool = True
    query_decomposition: bool = True
    multi_query: bool = False
    max_query_variants: int = Field(3, ge=1, le=5)
    parent_context: bool = True
    context_token_limit: int = Field(3500, ge=256, le=32000)
    adaptive_retrieval: bool = True
    max_retrieval_rounds: int = Field(2, ge=1, le=3)
    min_relevance: float = Field(0.2, ge=0, le=1, description="Minimum relevance probability for evidence")


class GenerationConfig(_Strict):
    provider: Literal["auto", "openai", "gemini", "ollama", "anthropic", "openai_compatible", "none"] = "auto"
    model: str | None = None
    temperature: float = Field(0.1, ge=0, le=2)
    max_tokens: int = Field(1200, ge=64, le=8000)
    answer_style: AnswerStyle = "detailed"
    verify_answer: bool = True


class RAGConfig(_Strict):
    retrieval: RetrievalConfig = Field(default_factory=RetrievalConfig)
    generation: GenerationConfig = Field(default_factory=GenerationConfig)


class SearchFilters(_Strict):
    document_ids: list[str] = Field(default_factory=list)
    file_types: list[str] = Field(default_factory=list)
    date_from: str | None = None  # ISO date (document upload date)
    date_to: str | None = None
    section_contains: str | None = None
    page_from: int | None = Field(None, ge=1)
    page_to: int | None = Field(None, ge=1)
    tags: dict[str, str] = Field(default_factory=dict)
