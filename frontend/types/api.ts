// Types mirror the FastAPI response models (backend/app/schemas & api modules).
export type UUID = string;
/** Loosely-structured JSON from the server (metadata, pipeline stages). The one sanctioned `any`. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type JsonObject = Record<string, any>;
export type Role = "owner" | "admin" | "member" | "viewer";
export type EvidenceLevel = "strong" | "moderate" | "weak" | "insufficient";
export type AnswerStyle = "concise" | "detailed" | "executive" | "technical" | "academic" | "bullets" | "json";

export interface ApiErrorBody {
  error: { code: string; message: string; details?: unknown; request_id?: string };
}
export interface Paged<T> { items: T[]; total: number; page?: number; page_size?: number }

export interface User {
  id: UUID; email: string; full_name: string; email_verified: boolean;
  preferences: Record<string, unknown>; created_at: string;
}
export interface Workspace {
  id: UUID; name: string; description: string; is_personal: boolean; role: Role | null;
  settings: { ai?: Partial<GenerationConfig> } & Record<string, unknown>; retention_days: number | null; created_at: string;
}
export interface Member { user_id: UUID; email: string; full_name: string; role: Role; created_at: string }
export interface SessionInfo { id: UUID; user_agent: string | null; ip_address: string | null; created_at: string; last_used_at: string; expires_at: string; current: boolean }

export interface ChunkingConfig {
  strategy: "structure" | "recursive" | "semantic" | "parent_child";
  chunk_size: number; chunk_overlap: number; parent_chunk_size: number; semantic_breakpoint_percentile: number;
  min_chunk_tokens: number; table_aware: boolean; contextual_retrieval: boolean;
}
export interface RetrievalConfig {
  method: "hybrid" | "dense" | "sparse"; top_k: number; candidate_k: number; dense_weight: number; sparse_weight: number;
  rrf_k: number; rerank: boolean; rerank_top_n: number; use_mmr: boolean; mmr_lambda: number; query_rewrite: boolean;
  query_decomposition: boolean; multi_query: boolean; max_query_variants: number; parent_context: boolean;
  context_token_limit: number; adaptive_retrieval: boolean; max_retrieval_rounds: number; min_relevance: number;
}
export interface GenerationConfig {
  provider: "auto" | "openai" | "gemini" | "ollama" | "anthropic" | "openai_compatible" | "none";
  model: string | null; temperature: number; max_tokens: number; answer_style: AnswerStyle; verify_answer: boolean;
}
export interface KBStats { document_count: number; completed_count: number; failed_count: number; processing_count: number; chunk_count: number; page_count: number; total_bytes: number }
export interface KnowledgeBase {
  id: UUID; workspace_id: UUID; name: string; description: string; instructions: string; status: "active" | "archived";
  is_demo: boolean; embedding_provider: string; embedding_model: string; embedding_dim: number;
  chunking_config: ChunkingConfig; retrieval_config: RetrievalConfig; created_at: string; updated_at: string;
  stats: KBStats | null; notice?: string | null;
}
export interface DocumentItem {
  id: UUID; workspace_id: UUID; knowledge_base_id: UUID; knowledge_base_name: string | null; title: string; file_name: string;
  file_type: string; mime_type: string; size_bytes: number; current_version: number; status: string; error: string | null;
  page_count: number; chunk_count: number; language: string | null; author: string | null; doc_created_at: string | null;
  doc_metadata: JsonObject; tags: Record<string, string>; is_demo: boolean; processing_ms: number | null;
  processed_at: string | null; created_at: string; updated_at: string; progress: number | null;
}
export interface Job {
  id: UUID; document_id: UUID; kind: string; status: string; progress: number; error: string | null; attempt: number;
  cancel_requested: boolean; stage_timings: Record<string, number>; warnings: string[]; started_at: string | null;
  finished_at: string | null; created_at: string;
}
export interface PageText { page_number: number; label: string | null; text: string; is_ocr: boolean; ocr_confidence: number | null; char_count: number; width: number | null; height: number | null; quality: JsonObject }
export interface Chunk {
  id: UUID; document_id: UUID; parent_id: UUID | null; chunk_index: number; kind: string; is_retrievable: boolean;
  content: string; context: string | null; section: string | null; heading_path: string[]; page_start: number | null;
  page_end: number | null; token_count: number; source_type: string; chunk_metadata: JsonObject;
}
export interface Citation {
  id?: UUID; marker: number; chunk_id: UUID | null; document_id: UUID | null; document_title: string; file_name: string;
  file_type?: string; page: number | null; section: string | null; excerpt: string; highlight?: string; valid: boolean;
  support_score: number | null; used_in_answer: boolean; relevance?: number; location?: string; injection_flags?: string[];
}
export interface Message {
  id: UUID; role: "user" | "assistant"; content: string; status: string; evidence_quality: EvidenceLevel | null;
  evidence_details: JsonObject; generation_mode: "llm" | "extractive" | null; model: string | null;
  retrieval_execution_id: UUID | null; usage: Record<string, number>; created_at: string; citations: Citation[];
}
export interface Conversation {
  id: UUID; workspace_id: UUID; title: string; knowledge_base_ids: UUID[]; document_ids: UUID[]; answer_style: AnswerStyle;
  created_at: string; updated_at: string; message_count?: number | null; messages?: Message[];
}
export interface SearchResult {
  marker: number; chunk_id: UUID; document_id: UUID; knowledge_base_id: UUID; title: string; file_name: string; file_type: string;
  page: number | null; page_end: number | null; section: string | null; excerpt: string; relevance: number; location: string;
  source_type: string; injection_flags: string[]; scores: JsonObject; highlights: [number, number][]; search_method: string;
}
export interface AgentRun {
  id: UUID; workspace_id: UUID; kind: string; status: string; input: JsonObject; error: string | null;
  created_at: string; updated_at: string; finished_at: string | null; step_count: number;
  output?: JsonObject; steps?: { node: string; at: string; message?: string; [k: string]: unknown }[];
}
export interface SourceRef {
  marker: number; chunk_id: UUID; document_id: UUID; document_title: string; file_name: string; file_type?: string;
  page: number | null; section: string | null; excerpt: string; location: string; relevance?: number | null;
}
export interface EvalDataset { id: UUID; workspace_id: UUID; knowledge_base_id: UUID; name: string; description: string; question_count: number; created_at: string; updated_at: string; questions?: EvalQuestion[] }
export interface EvalQuestion { id: UUID; question: string; expected_answer: string; expected_document_ids: UUID[]; expected_chunk_ids: UUID[]; expected_facts: string[]; difficulty: string; category: string }
export interface EvalRun {
  id: UUID; dataset_id: UUID; experiment_id: UUID | null; config_id: UUID | null; name: string; status: string;
  config: JsonObject; metrics: Record<string, number>; progress: number; question_count: number; failure_count: number;
  error: string | null; created_at: string; started_at: string | null; finished_at: string | null;
  results?: { id: UUID; question: string; answer: string; metrics: Record<string, number>; latency_ms: number; error: string | null; retrieval_execution_id: UUID | null }[];
}
export interface ExperimentConfig { id: UUID; name: string; description: string; config: { retrieval: RetrievalConfig; generation: GenerationConfig; use_llm_judge: boolean }; created_at: string }
export interface Experiment { id: UUID; name: string; description: string; dataset_id: UUID; created_at: string; runs: EvalRun[]; best_run_id: UUID | null; ranking_metric: string; ranking_components: string[]; status: string }
export interface ReportSection { id: UUID; position: number; title: string; instructions: string; content: string; citations: SourceRef[]; evidence_quality: EvidenceLevel | null; status: string; edited: boolean; updated_at: string }
export interface Report { id: UUID; workspace_id: UUID; title: string; report_type: string; topic: string; status: string; progress: number; error: string | null; knowledge_base_ids: UUID[]; document_ids: UUID[]; created_at: string; updated_at: string; sections?: ReportSection[] }
export interface Capabilities {
  llm: { active_provider: string | null; active_model: string | null; mode: "llm" | "extractive"; providers: { id: string; label: string; configured: boolean; default_model: string | null }[] };
  embeddings: { provider: string; model: string; dim: number; device: string };
  reranker: { provider: string; model: string }; ocr: { available: boolean; engine: string | null };
  upload: { max_mb: number; types: string[] }; observability: { langsmith: boolean; otel: boolean }; demo_mode: boolean; storage: string;
}
