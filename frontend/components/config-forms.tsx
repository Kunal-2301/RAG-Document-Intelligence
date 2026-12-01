"use client";

import { ChevronDown } from "lucide-react";
import { useState, type ReactNode } from "react";

import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import type { ChunkingConfig, GenerationConfig, RetrievalConfig } from "@/types/api";

export const DEFAULT_RETRIEVAL: RetrievalConfig = {
  method: "hybrid", top_k: 6, candidate_k: 30, dense_weight: 1, sparse_weight: 1, rrf_k: 60, rerank: true, rerank_top_n: 25,
  use_mmr: true, mmr_lambda: 0.75, query_rewrite: true, query_decomposition: true, multi_query: false, max_query_variants: 3,
  parent_context: true, context_token_limit: 3500, adaptive_retrieval: true, max_retrieval_rounds: 2, min_relevance: 0.2,
};
export const DEFAULT_GENERATION: GenerationConfig = {
  provider: "auto", model: null, temperature: 0.1, max_tokens: 1200, answer_style: "detailed", verify_answer: true,
};
export const DEFAULT_CHUNKING: ChunkingConfig = {
  strategy: "structure", chunk_size: 350, chunk_overlap: 50, parent_chunk_size: 1200, semantic_breakpoint_percentile: 90,
  min_chunk_tokens: 20, table_aware: true, contextual_retrieval: false,
};

function Row({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-4 py-1.5">
      <div className="min-w-0">
        <Label className="text-sm font-normal">{label}</Label>
        {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
      </div>
      <div className="shrink-0">{children}</div>
    </div>
  );
}

function NumberInput({ value, onChange, min, max, step = 1, label }: { value: number; onChange: (v: number) => void; min: number; max: number; step?: number; label: string }) {
  return (
    <Input
      aria-label={label}
      type="number"
      className="h-8 w-24 text-right tabular-nums"
      value={value}
      min={min}
      max={max}
      step={step}
      onChange={(e) => {
        const v = Number(e.target.value);
        if (!Number.isNaN(v)) onChange(Math.min(max, Math.max(min, v)));
      }}
    />
  );
}

function SliderRow({ label, hint, value, onChange, min, max, step }: { label: string; hint?: string; value: number; onChange: (v: number) => void; min: number; max: number; step: number }) {
  return (
    <Row label={`${label}: ${value}`} hint={hint}>
      <Slider aria-label={label} className="w-40" value={[value]} min={min} max={max} step={step} onValueChange={([v]) => onChange(v)} />
    </Row>
  );
}

function Advanced({ children, defaultOpen = false }: { children: ReactNode; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <CollapsibleTrigger className="flex items-center gap-1 py-2 text-sm font-medium text-primary">
        <ChevronDown className={`size-4 transition-transform ${open ? "rotate-180" : ""}`} /> Advanced settings
      </CollapsibleTrigger>
      <CollapsibleContent className="divide-y rounded-lg border px-3">{children}</CollapsibleContent>
    </Collapsible>
  );
}

export function RetrievalConfigForm({ value, onChange, advancedOpen }: { value: RetrievalConfig; onChange: (v: RetrievalConfig) => void; advancedOpen?: boolean }) {
  const set = <K extends keyof RetrievalConfig>(k: K, v: RetrievalConfig[K]) => onChange({ ...value, [k]: v });
  return (
    <div className="space-y-1">
      <Row label="Retrieval method" hint="Hybrid fuses semantic and keyword search with RRF.">
        <Select value={value.method} onValueChange={(v) => set("method", v as RetrievalConfig["method"])}>
          <SelectTrigger className="w-32" aria-label="Retrieval method"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="hybrid">Hybrid</SelectItem>
            <SelectItem value="dense">Dense (vector)</SelectItem>
            <SelectItem value="sparse">Sparse (keyword)</SelectItem>
          </SelectContent>
        </Select>
      </Row>
      <Row label="Passages given to the model (top K)"><NumberInput label="Top K" value={value.top_k} min={1} max={30} onChange={(v) => set("top_k", v)} /></Row>
      <Row label="Cross-encoder reranking" hint="More accurate ordering; adds ~100-500 ms on CPU."><Switch checked={value.rerank} onCheckedChange={(v) => set("rerank", v)} aria-label="Reranking" /></Row>
      <Row label="Query rewriting & decomposition" hint="Requires an LLM provider; skipped otherwise.">
        <Switch checked={value.query_rewrite && value.query_decomposition} onCheckedChange={(v) => onChange({ ...value, query_rewrite: v, query_decomposition: v })} aria-label="Query rewriting" />
      </Row>
      <Advanced defaultOpen={advancedOpen}>
        <Row label="Candidates per retriever"><NumberInput label="Candidates" value={value.candidate_k} min={5} max={200} onChange={(v) => set("candidate_k", v)} /></Row>
        <SliderRow label="Dense weight" value={value.dense_weight} min={0} max={3} step={0.1} onChange={(v) => set("dense_weight", v)} />
        <SliderRow label="Sparse weight" value={value.sparse_weight} min={0} max={3} step={0.1} onChange={(v) => set("sparse_weight", v)} />
        <Row label="RRF k" hint="Higher flattens rank differences."><NumberInput label="RRF k" value={value.rrf_k} min={1} max={200} onChange={(v) => set("rrf_k", v)} /></Row>
        <Row label="Rerank top N"><NumberInput label="Rerank top N" value={value.rerank_top_n} min={1} max={100} onChange={(v) => set("rerank_top_n", v)} /></Row>
        <Row label="MMR diversity"><Switch checked={value.use_mmr} onCheckedChange={(v) => set("use_mmr", v)} aria-label="MMR" /></Row>
        <SliderRow label="MMR λ (relevance vs diversity)" value={value.mmr_lambda} min={0} max={1} step={0.05} onChange={(v) => set("mmr_lambda", v)} />
        <Row label="Multi-query variants"><Switch checked={value.multi_query} onCheckedChange={(v) => set("multi_query", v)} aria-label="Multi-query" /></Row>
        <Row label="Max query variants"><NumberInput label="Max variants" value={value.max_query_variants} min={1} max={5} onChange={(v) => set("max_query_variants", v)} /></Row>
        <Row label="Include parent context" hint="For parent-child chunking."><Switch checked={value.parent_context} onCheckedChange={(v) => set("parent_context", v)} aria-label="Parent context" /></Row>
        <Row label="Context token limit"><NumberInput label="Context tokens" value={value.context_token_limit} min={256} max={32000} step={256} onChange={(v) => set("context_token_limit", v)} /></Row>
        <Row label="Adaptive retrieval" hint="Retry once with a broadened query when evidence is weak."><Switch checked={value.adaptive_retrieval} onCheckedChange={(v) => set("adaptive_retrieval", v)} aria-label="Adaptive retrieval" /></Row>
        <Row label="Max retrieval rounds"><NumberInput label="Rounds" value={value.max_retrieval_rounds} min={1} max={3} onChange={(v) => set("max_retrieval_rounds", v)} /></Row>
        <SliderRow label="Minimum relevance" hint="Passages below this reranker probability are not treated as evidence." value={value.min_relevance} min={0} max={1} step={0.05} onChange={(v) => set("min_relevance", v)} />
      </Advanced>
    </div>
  );
}

export function GenerationConfigForm({ value, onChange }: { value: GenerationConfig; onChange: (v: GenerationConfig) => void }) {
  const set = <K extends keyof GenerationConfig>(k: K, v: GenerationConfig[K]) => onChange({ ...value, [k]: v });
  return (
    <div className="space-y-1">
      <Row label="Provider" hint="Keys are configured on the server (.env), never in the browser.">
        <Select value={value.provider} onValueChange={(v) => set("provider", v as GenerationConfig["provider"])}>
          <SelectTrigger className="w-44" aria-label="Provider"><SelectValue /></SelectTrigger>
          <SelectContent>
            {[["auto", "Auto (first configured)"], ["openai", "OpenAI"], ["anthropic", "Anthropic"], ["gemini", "Gemini"], ["ollama", "Ollama"], ["openai_compatible", "OpenAI-compatible"], ["none", "None (extractive)"]].map(([v, l]) => (
              <SelectItem key={v} value={v}>{l}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Row>
      <Row label="Model override" hint="Blank uses the provider default.">
        <Input aria-label="Model" className="h-8 w-44" value={value.model ?? ""} placeholder="default" onChange={(e) => set("model", e.target.value || null)} />
      </Row>
      <Row label="Answer style">
        <Select value={value.answer_style} onValueChange={(v) => set("answer_style", v as GenerationConfig["answer_style"])}>
          <SelectTrigger className="w-36" aria-label="Answer style"><SelectValue /></SelectTrigger>
          <SelectContent>
            {["concise", "detailed", "executive", "technical", "academic", "bullets", "json"].map((s) => <SelectItem key={s} value={s} className="capitalize">{s}</SelectItem>)}
          </SelectContent>
        </Select>
      </Row>
      <SliderRow label="Temperature" value={value.temperature} min={0} max={1.5} step={0.05} onChange={(v) => set("temperature", v)} />
      <Row label="Max output tokens"><NumberInput label="Max tokens" value={value.max_tokens} min={64} max={8000} step={64} onChange={(v) => set("max_tokens", v)} /></Row>
      <Row label="Verify answers" hint="Runs the verification agent (LLM judge) after generation."><Switch checked={value.verify_answer} onCheckedChange={(v) => set("verify_answer", v)} aria-label="Verify answers" /></Row>
    </div>
  );
}

export function ChunkingConfigForm({ value, onChange }: { value: ChunkingConfig; onChange: (v: ChunkingConfig) => void }) {
  const set = <K extends keyof ChunkingConfig>(k: K, v: ChunkingConfig[K]) => onChange({ ...value, [k]: v });
  return (
    <div className="space-y-1">
      <Row label="Chunking strategy" hint="Structure-aware keeps headings, tables, slides and pages intact.">
        <Select value={value.strategy} onValueChange={(v) => set("strategy", v as ChunkingConfig["strategy"])}>
          <SelectTrigger className="w-40" aria-label="Chunking strategy"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="structure">Structure-aware</SelectItem>
            <SelectItem value="recursive">Recursive</SelectItem>
            <SelectItem value="semantic">Semantic</SelectItem>
            <SelectItem value="parent_child">Parent–child</SelectItem>
          </SelectContent>
        </Select>
      </Row>
      <Advanced>
        <Row label="Chunk size (tokens)"><NumberInput label="Chunk size" value={value.chunk_size} min={64} max={2000} step={16} onChange={(v) => set("chunk_size", v)} /></Row>
        <Row label="Overlap (tokens)"><NumberInput label="Overlap" value={value.chunk_overlap} min={0} max={Math.max(0, value.chunk_size - 1)} step={8} onChange={(v) => set("chunk_overlap", v)} /></Row>
        <Row label="Parent chunk size" hint="Parent–child only."><NumberInput label="Parent size" value={value.parent_chunk_size} min={256} max={6000} step={64} onChange={(v) => set("parent_chunk_size", v)} /></Row>
        <SliderRow label="Semantic breakpoint percentile" value={value.semantic_breakpoint_percentile} min={50} max={99} step={1} onChange={(v) => set("semantic_breakpoint_percentile", v)} />
        <Row label="Minimum chunk tokens"><NumberInput label="Min tokens" value={value.min_chunk_tokens} min={1} max={500} onChange={(v) => set("min_chunk_tokens", v)} /></Row>
        <Row label="Table-aware splitting"><Switch checked={value.table_aware} onCheckedChange={(v) => set("table_aware", v)} aria-label="Table aware" /></Row>
        <Row label="Contextual retrieval" hint="LLM writes a situating sentence per chunk (needs a provider; slower ingestion)."><Switch checked={value.contextual_retrieval} onCheckedChange={(v) => set("contextual_retrieval", v)} aria-label="Contextual retrieval" /></Row>
      </Advanced>
    </div>
  );
}
