"use client";

import { useMutation } from "@tanstack/react-query";
import { FileSearch, Loader2, Search } from "lucide-react";
import Link from "next/link";
import { useState, type ReactNode } from "react";

import { EmptyState, ErrorState, ScopePicker } from "@/components/common";
import { viewerHref } from "@/components/markdown";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { api } from "@/lib/api";
import { useWorkspaceId } from "@/lib/auth";
import { ms } from "@/lib/format";
import type { SearchResult } from "@/types/api";

interface SearchResponse { query: string; execution_id: string; results: SearchResult[]; timings: Record<string, number>; total_candidates: number }

function Highlight({ text, spans }: { text: string; spans: [number, number][] }) {
  const parts: ReactNode[] = [];
  let last = 0;
  spans.forEach(([a, b], i) => {
    if (a < last) return;
    parts.push(text.slice(last, a));
    parts.push(<mark key={i} className="hl">{text.slice(a, b)}</mark>);
    last = b;
  });
  parts.push(text.slice(last));
  return <>{parts}</>;
}

export function SearchPanel({ fixedKbId }: { fixedKbId?: string }) {
  const ws = useWorkspaceId();
  const [query, setQuery] = useState("");
  const [method, setMethod] = useState<"hybrid" | "dense" | "sparse">("hybrid");
  const [rerank, setRerank] = useState(true);
  const [topK, setTopK] = useState(10);
  const [kbIds, setKbIds] = useState<string[]>(fixedKbId ? [fixedKbId] : []);
  const [docIds, setDocIds] = useState<string[]>([]);
  const [fileType, setFileType] = useState("any");
  const [section, setSection] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");

  const m = useMutation({
    mutationFn: () =>
      api<SearchResponse>("/search", {
        json: {
          workspace_id: ws, query, method, rerank, top_k: topK, knowledge_base_ids: kbIds,
          filters: {
            document_ids: docIds, file_types: fileType === "any" ? [] : [fileType], section_contains: section || null,
            date_from: from || null, date_to: to || null,
          },
        },
      }),
  });

  return (
    <div className="space-y-4">
      <form className="flex flex-col gap-2 sm:flex-row" onSubmit={(e) => { e.preventDefault(); if (query.trim()) m.mutate(); }}>
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
          <Input aria-label="Search query" className="h-9 pl-8" placeholder="Search across your documents…" value={query} onChange={(e) => setQuery(e.target.value)} maxLength={1000} />
        </div>
        <Button type="submit" className="h-9" disabled={!query.trim() || m.isPending}>{m.isPending && <Loader2 className="size-4 animate-spin" />} Search</Button>
      </form>
      <div className="flex flex-wrap items-center gap-2 rounded-lg border bg-card p-2.5">
        <Select value={method} onValueChange={(v) => setMethod(v as typeof method)}>
          <SelectTrigger className="w-36" size="sm" aria-label="Search method"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="hybrid">Hybrid</SelectItem>
            <SelectItem value="dense">Semantic</SelectItem>
            <SelectItem value="sparse">Keyword</SelectItem>
          </SelectContent>
        </Select>
        <label className="flex items-center gap-1.5 text-sm"><Switch checked={rerank} onCheckedChange={setRerank} aria-label="Rerank" /> Rerank</label>
        <Select value={String(topK)} onValueChange={(v) => setTopK(Number(v))}>
          <SelectTrigger className="w-24" size="sm" aria-label="Results"><SelectValue /></SelectTrigger>
          <SelectContent>{[5, 10, 20, 50].map((n) => <SelectItem key={n} value={String(n)}>{n} results</SelectItem>)}</SelectContent>
        </Select>
        {!fixedKbId ? <ScopePicker kbIds={kbIds} docIds={docIds} onKbIds={setKbIds} onDocIds={setDocIds} /> : <ScopePicker hideKb kbIds={kbIds} docIds={docIds} onKbIds={setKbIds} onDocIds={setDocIds} />}
        <Select value={fileType} onValueChange={setFileType}>
          <SelectTrigger className="w-28" size="sm" aria-label="File type"><SelectValue /></SelectTrigger>
          <SelectContent>{["any", "pdf", "docx", "xlsx", "pptx", "csv", "html", "md", "txt"].map((t) => <SelectItem key={t} value={t}>{t === "any" ? "Any type" : t.toUpperCase()}</SelectItem>)}</SelectContent>
        </Select>
        <Input aria-label="Section contains" className="h-7 w-36 text-sm" placeholder="Section contains…" value={section} onChange={(e) => setSection(e.target.value)} />
        <div className="flex items-center gap-1">
          <Label htmlFor="from" className="text-xs text-muted-foreground">Uploaded</Label>
          <Input id="from" type="date" className="h-7 w-36 text-sm" value={from} onChange={(e) => setFrom(e.target.value)} />
          <span className="text-xs text-muted-foreground">to</span>
          <Input aria-label="Uploaded until" type="date" className="h-7 w-36 text-sm" value={to} onChange={(e) => setTo(e.target.value)} />
        </div>
      </div>

      {m.isError && <ErrorState error={m.error} onRetry={() => m.mutate()} />}
      {m.data && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-muted-foreground">
            <span>{m.data.results.length} results from {m.data.total_candidates} candidates · {ms(m.data.timings.retrieval_total_ms)}</span>
            <Button asChild variant="ghost" size="sm"><Link href={`/inspector/${m.data.execution_id}`}><FileSearch className="size-4" /> Inspect ranking</Link></Button>
          </div>
          {m.data.results.length === 0 ? <EmptyState title="No matching passages" description="Try different wording, the semantic method, or fewer filters." /> : (
            <ol className="space-y-2">
              {m.data.results.map((r, i) => (
                <li key={r.chunk_id} className="rounded-xl border bg-card p-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs tabular-nums text-muted-foreground">#{i + 1}</span>
                    <Link href={viewerHref({ document_id: r.document_id, chunk_id: r.chunk_id, page: r.page })!} className="font-medium hover:underline">{r.title}</Link>
                    <Badge variant="secondary" className="text-[0.65rem] uppercase">{r.file_type}</Badge>
                    <span className="text-xs text-muted-foreground">{r.location}</span>
                    <span className="ml-auto flex gap-1.5 text-xs tabular-nums text-muted-foreground">
                      {r.scores.rerank != null && <Badge variant="outline">rerank {Number(r.scores.rerank).toFixed(3)}</Badge>}
                      <Badge variant="outline">rrf {Number(r.scores.rrf).toFixed(4)}</Badge>
                      {Object.values(r.scores.dense ?? {})[0] != null && <Badge variant="outline">cos {Number(Object.values(r.scores.dense)[0]).toFixed(3)}</Badge>}
                      <Badge variant="outline">{r.search_method}</Badge>
                    </span>
                  </div>
                  <p className="mt-2 whitespace-pre-wrap text-sm leading-relaxed text-foreground/90"><Highlight text={r.excerpt} spans={r.highlights} /></p>
                </li>
              ))}
            </ol>
          )}
        </div>
      )}
      {!m.data && !m.isPending && !m.isError && <EmptyState icon={<Search className="size-8" />} title="Search your knowledge" description="Hybrid search combines meaning (embeddings) with exact keywords (full-text), then reranks with a cross-encoder." />}
    </div>
  );
}
