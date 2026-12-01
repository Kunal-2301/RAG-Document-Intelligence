"use client";

import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, ChevronDown, MessagesSquare } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type ReactNode } from "react";

import { ErrorState, EvidenceBadge, LoadingRows, PageHeader } from "@/components/common";
import { viewerHref } from "@/components/markdown";
import { Badge } from "@/components/ui/badge";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { api } from "@/lib/api";
import { dateTime, ms } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { JsonObject } from "@/types/api";

interface Row { chunk_id: string | null; rank: number; score: number | null; query_label: string | null; title?: string; file_name?: string; page?: number | null; section?: string | null; excerpt?: string; document_id?: string; kind?: string; deleted?: boolean }
interface Exec {
  id: string; query: string; source: string; config: JsonObject; stages: JsonObject; timings: Record<string, number>;
  context_token_count: number; model: string | null; created_at: string; results: Record<string, Row[]>;
  answer: { id: string; content: string; evidence_quality: string | null; conversation_id: string } | null;
}

function Stage({ n, title, summary, children, defaultOpen = false, warn }: { n: number; title: string; summary: ReactNode; children: ReactNode; defaultOpen?: boolean; warn?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <Collapsible open={open} onOpenChange={setOpen} className="relative pl-9">
      <span className={cn("absolute left-0 top-3 flex size-6 items-center justify-center rounded-full border bg-card text-xs font-semibold tabular-nums", warn && "border-warning text-[oklch(0.5_0.12_70)]")}>{n}</span>
      <div className="rounded-xl border bg-card">
        <CollapsibleTrigger className="flex w-full items-center gap-3 px-4 py-3 text-left">
          <span className="font-medium">{title}</span>
          <span className="min-w-0 flex-1 truncate text-sm text-muted-foreground">{summary}</span>
          <ChevronDown className={cn("size-4 shrink-0 transition-transform", open && "rotate-180")} />
        </CollapsibleTrigger>
        <CollapsibleContent className="border-t px-4 py-3 text-sm">{children}</CollapsibleContent>
      </div>
    </Collapsible>
  );
}

function ResultTable({ rows, scoreLabel = "Score", showLabel = false }: { rows: Row[]; scoreLabel?: string; showLabel?: boolean }) {
  if (!rows?.length) return <p className="text-muted-foreground">No results.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <thead><tr className="text-left text-muted-foreground"><th className="py-1 pr-2">#</th><th className="pr-2">Passage</th>{showLabel && <th className="pr-2">Query</th>}<th className="pr-2 text-right">{scoreLabel}</th></tr></thead>
        <tbody className="divide-y">
          {rows.map((r, i) => (
            <tr key={`${r.chunk_id}-${i}`} className="align-top">
              <td className="py-1.5 pr-2 tabular-nums text-muted-foreground">{r.rank}</td>
              <td className="pr-2">
                {r.deleted || !r.document_id ? <span className="text-muted-foreground">(source deleted)</span> : (
                  <>
                    <Link href={viewerHref({ document_id: r.document_id, chunk_id: r.chunk_id, page: r.page ?? null })!} className="font-medium hover:underline">{r.title}</Link>
                    <span className="text-muted-foreground">{r.page ? ` · p.${r.page}` : ""}{r.section ? ` · ${r.section.split(" › ").pop()}` : ""}</span>
                    <p className="line-clamp-2 text-muted-foreground">{r.excerpt}</p>
                  </>
                )}
              </td>
              {showLabel && <td className="pr-2"><Badge variant="outline" className="text-[0.65rem]">{r.query_label}</Badge></td>}
              <td className="pr-2 text-right font-mono tabular-nums">{r.score != null ? r.score.toFixed(4) : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function group(rows: Row[] | undefined) {
  const out: Record<string, Row[]> = {};
  for (const r of rows ?? []) (out[r.query_label ?? "original"] ??= []).push(r);
  return out;
}

export default function ExecutionPage() {
  const { id } = useParams<{ id: string }>();
  const q = useQuery({ queryKey: ["execution", id], queryFn: () => api<Exec>(`/retrieval/executions/${id}`) });
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (q.isPending) return <LoadingRows rows={10} />;
  const x = q.data;
  const s = x.stages;
  const plan = s.query_plan ?? {};
  const dense = group(x.results.dense);
  const sparse = group(x.results.sparse);
  const gen = s.generation;
  const val = s.citation_validation;
  const ver = s.verification;
  const timingEntries = Object.entries(x.timings).filter(([k]) => k.endsWith("_ms") && !["total_ms", "retrieval_total_ms"].includes(k));
  const maxT = Math.max(1, ...timingEntries.map(([, v]) => v));
  let n = 0;
  return (
    <div>
      <Link href="/inspector" className="mb-2 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="size-4" /> Retrieval inspector</Link>
      <PageHeader title={x.query} description={`${x.source} · ${dateTime(x.created_at)} · ${x.context_token_count} context tokens · ${ms(x.timings.total_ms ?? x.timings.retrieval_total_ms)} total`}
        actions={<>{s.evidence?.level && <EvidenceBadge level={s.evidence.level} />}{x.answer && <Link href={`/chat/${x.answer.conversation_id}`} className="inline-flex items-center gap-1 text-sm text-primary hover:underline"><MessagesSquare className="size-4" /> Open conversation</Link>}</>} />
      <div className="mb-6 rounded-xl border bg-card p-4">
        <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Latency breakdown</p>
        <div className="space-y-1">
          {timingEntries.map(([k, v]) => (
            <div key={k} className="flex items-center gap-2 text-xs">
              <span className="w-36 shrink-0 text-muted-foreground">{k.replace(/_ms$/, "").replace(/_/g, " ")}</span>
              <div className="h-2 flex-1 rounded bg-muted"><div className="h-2 rounded bg-primary/70" style={{ width: `${Math.max(1, (v / maxT) * 100)}%` }} /></div>
              <span className="w-16 text-right tabular-nums">{ms(v)}</span>
            </div>
          ))}
          {x.timings.llm_input_tokens != null && <p className="pt-1 text-xs text-muted-foreground">LLM tokens: {x.timings.llm_input_tokens} in / {x.timings.llm_output_tokens} out</p>}
        </div>
      </div>
      <div className="relative space-y-3 before:absolute before:bottom-3 before:left-3 before:top-3 before:w-px before:bg-border">
        <Stage n={++n} title="Question classification" summary={`${s.classification?.type}${s.classification?.complex ? " · complex" : ""}`}>
          <pre className="rounded bg-muted p-2 text-xs">{JSON.stringify(s.classification, null, 2)}</pre>
        </Stage>
        <Stage n={++n} title="Query enhancement" summary={`planner: ${plan.planner}${plan.rewrite ? " · rewritten" : ""}${plan.sub_questions?.length ? ` · ${plan.sub_questions.length} sub-questions` : ""}`} defaultOpen>
          <dl className="grid gap-2 sm:grid-cols-[10rem_1fr]">
            <dt className="text-muted-foreground">Original</dt><dd>{x.query}</dd>
            <dt className="text-muted-foreground">Standalone</dt><dd>{plan.standalone}</dd>
            <dt className="text-muted-foreground">Rewrite</dt><dd>{plan.rewrite ?? <span className="text-muted-foreground">— ({x.config.query_rewrite ? "not needed / no LLM" : "disabled"})</span>}</dd>
            <dt className="text-muted-foreground">Variants</dt><dd>{plan.variants?.length ? plan.variants.join(" | ") : "—"}</dd>
            <dt className="text-muted-foreground">Sub-questions</dt><dd>{plan.sub_questions?.length ? <ol className="list-decimal pl-5">{plan.sub_questions.map((q: string) => <li key={q}>{q}</li>)}</ol> : "—"}</dd>
            {plan.planner_error && <><dt className="text-muted-foreground">Planner error</dt><dd className="text-destructive">{plan.planner_error}</dd></>}
          </dl>
        </Stage>
        <Stage n={++n} title="Metadata filters" summary={`${s.filters?.knowledge_base_ids?.length ?? 0} knowledge base(s)${Object.keys(s.filters ?? {}).length > 2 ? " · filtered" : ""}`}>
          <pre className="overflow-x-auto rounded bg-muted p-2 text-xs">{JSON.stringify(s.filters, null, 2)}</pre>
        </Stage>
        {x.config.method !== "sparse" && (
          <Stage n={++n} title="Dense retrieval (pgvector, cosine)" summary={`${Object.keys(dense).length} quer${Object.keys(dense).length === 1 ? "y" : "ies"} · top ${x.config.candidate_k} candidates each`}>
            {Object.entries(dense).map(([label, rows]) => <div key={label} className="mb-3"><Badge variant="outline" className="mb-1">{label}</Badge><ResultTable rows={rows} scoreLabel="Cosine" /></div>)}
          </Stage>
        )}
        {x.config.method !== "dense" && (
          <Stage n={++n} title="Sparse retrieval (Postgres full-text)" summary={`${Object.keys(sparse).length} quer${Object.keys(sparse).length === 1 ? "y" : "ies"} · ts_rank_cd`}>
            {Object.entries(sparse).map(([label, rows]) => <div key={label} className="mb-3"><Badge variant="outline" className="mb-1">{label}</Badge><ResultTable rows={rows} scoreLabel="ts_rank" /></div>)}
          </Stage>
        )}
        <Stage n={++n} title="Hybrid fusion" summary={`${s.fusion?.method} · k=${s.fusion?.rrf_k} · weights dense ${s.fusion?.weights?.dense} / sparse ${s.fusion?.weights?.sparse} · ${s.fusion?.candidates} candidates`}>
          <ResultTable rows={x.results.hybrid ?? []} scoreLabel="RRF" />
        </Stage>
        <Stage n={++n} title="Reranking" summary={s.rerank?.enabled ? `${s.rerank.type} · ${s.rerank.model} · ${s.rerank.reranked} passages · probes: ${s.rerank.probes?.join(", ")}` : "disabled"}>
          {s.rerank?.enabled ? <ResultTable rows={x.results.rerank ?? []} scoreLabel="P(relevant)" showLabel /> : <p className="text-muted-foreground">Reranking disabled; relevance is the relative RRF score.</p>}
        </Stage>
        <Stage n={++n} title="Context quality check & adaptive retrieval" summary={`${s.quality_check?.rounds?.length ?? 1} round(s) · min relevance ${s.quality_check?.min_relevance}`} warn={(s.quality_check?.rounds?.length ?? 1) > 1}>
          <ul className="space-y-1">
            {s.quality_check?.rounds?.map((r: JsonObject) => <li key={r.round}>Round {r.round}: {r.relevant_candidates} relevant candidate(s), top relevance {r.top_relevance}{r.queries ? ` · broadened with ${r.queries.map((q: JsonObject) => q[0] ?? q.label).join(", ")}` : ""}</li>)}
          </ul>
        </Stage>
        <Stage n={++n} title="Context selection" summary={`${s.selection?.selected} passage(s) · ${s.selection?.context_tokens}/${s.selection?.context_token_limit} tokens${s.selection?.mmr ? ` · MMR λ=${s.selection.mmr_lambda}` : ""}`} defaultOpen warn={s.selection?.injection_flagged > 0}>
          {s.selection?.injection_flagged > 0 && <p className="mb-2 flex items-center gap-1 text-xs"><AlertTriangle className="size-3.5" /> {s.selection.injection_flagged} selected passage(s) contain instruction-like text; they were passed as escaped, untrusted data.</p>}
          <ResultTable rows={(x.results.selected ?? []).map((r) => ({ ...r, query_label: `S${r.rank}` }))} scoreLabel="Relevance" />
        </Stage>
        {gen && (
          <Stage n={++n} title="Answer generation" summary={`${gen.mode}${gen.model ? ` · ${gen.provider}:${gen.model}` : ""} · style ${gen.style} · temperature ${gen.temperature}`}>
            <dl className="grid gap-1.5 sm:grid-cols-[10rem_1fr]">
              <dt className="text-muted-foreground">Mode</dt><dd>{gen.mode === "llm" ? "LLM (evidence-grounded prompt)" : "Extractive (verbatim quotes, no LLM)"}</dd>
              <dt className="text-muted-foreground">Prompt</dt><dd>{gen.prompt?.system_prompt} · {gen.prompt?.sources} sources · {gen.prompt?.history_turns} history turns · instruction hierarchy + untrusted-source boundary</dd>
              <dt className="text-muted-foreground">Max tokens</dt><dd>{gen.max_tokens}</dd>
              {gen.notice && <><dt className="text-muted-foreground">Notice</dt><dd className="text-[oklch(0.5_0.12_70)]">{gen.notice}</dd></>}
            </dl>
            {x.answer && <div className="mt-3 rounded-md border bg-muted/40 p-3 text-xs whitespace-pre-wrap">{x.answer.content}</div>}
          </Stage>
        )}
        {val && (
          <Stage n={++n} title="Citation validation" summary={`validity ${Math.round(val.citation_validity * 100)}% · coverage ${Math.round(val.citation_coverage * 100)}%${val.invalid_markers.length ? ` · ${val.invalid_markers.length} invalid removed` : ""}`} warn={val.invalid_markers.length > 0 || val.citation_validity < 0.5}>
            <div className="space-y-2">
              {val.invalid_markers.length > 0 && <p className="text-destructive">Removed markers not issued for this answer: {val.invalid_markers.map((m: number) => `S${m}`).join(", ")}</p>}
              <table className="text-xs"><tbody>{Object.entries(val.citations as JsonObject).map(([m, c]) => <tr key={m}><td className="pr-3 font-medium">S{m}</td><td className="pr-3">{c.valid ? "supported" : "not supported"}</td><td className="pr-3">support {c.support}</td><td className="text-muted-foreground">{c.reason}</td></tr>)}</tbody></table>
              {val.unsupported_sentences.length > 0 && <div><p className="text-xs font-medium">Sentences without adequate support:</p><ul className="list-disc pl-5 text-xs text-muted-foreground">{val.unsupported_sentences.map((u: string) => <li key={u}>{u}</li>)}</ul></div>}
            </div>
          </Stage>
        )}
        {ver && (
          <Stage n={++n} title="Verification agent" summary={`${ver.recommendation}${ver.judge?.verdict ? ` · judge: ${ver.judge.verdict}` : ""}`} warn={ver.recommendation !== "accept"}>
            <pre className="overflow-x-auto rounded bg-muted p-2 text-xs">{JSON.stringify(ver, null, 2)}</pre>
          </Stage>
        )}
        <Stage n={++n} title="Evidence quality" summary={s.evidence?.level}>
          <pre className="overflow-x-auto rounded bg-muted p-2 text-xs">{JSON.stringify(s.evidence, null, 2)}</pre>
          <p className="mt-2 text-xs text-muted-foreground">Deterministic rubric over reranker relevance probabilities and citation validation (see docs/RAG.md) — not an LLM self-reported confidence.</p>
        </Stage>
        <Stage n={++n} title="Configuration" summary="retrieval parameters used for this run">
          <pre className="overflow-x-auto rounded bg-muted p-2 text-xs">{JSON.stringify(x.config, null, 2)}</pre>
        </Stage>
      </div>
    </div>
  );
}
