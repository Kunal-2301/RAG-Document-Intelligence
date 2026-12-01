"use client";

import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query";
import { FileSearch, Loader2, Play } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { EmptyState, ErrorState, EvidenceBadge, LoadingRows, PageHeader, ScopePicker } from "@/components/common";
import { DEFAULT_RETRIEVAL, RetrievalConfigForm } from "@/components/config-forms";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { useWorkspaceId } from "@/lib/auth";
import { errorMessage, ms, relative } from "@/lib/format";
import type { EvidenceLevel, RetrievalConfig } from "@/types/api";

interface ExecRow { id: string; query: string; source: string; model: string | null; created_at: string; evidence_level: EvidenceLevel | null; total_ms: number | null; selected: number | null }

export default function InspectorPage() {
  const ws = useWorkspaceId();
  const router = useRouter();
  const [source, setSource] = useState("all");
  const [page, setPage] = useState(1);
  const [query, setQuery] = useState("");
  const [kbIds, setKbIds] = useState<string[]>([]);
  const [docIds, setDocIds] = useState<string[]>([]);
  const [cfg, setCfg] = useState<RetrievalConfig>(DEFAULT_RETRIEVAL);
  const list = useQuery({ queryKey: ["executions", ws, source, page], queryFn: () => api<{ total: number; items: ExecRow[] }>("/retrieval/executions", { query: { workspace_id: ws, source: source === "all" ? undefined : source, page, page_size: 20 } }), placeholderData: keepPreviousData });
  const test = useMutation({
    mutationFn: () => api<{ execution_id: string }>("/retrieval/test", { json: { workspace_id: ws, query, knowledge_base_ids: kbIds, document_ids: docIds, retrieval: cfg } }),
    onSuccess: (r) => router.push(`/inspector/${r.execution_id}`),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const pages = Math.max(1, Math.ceil((list.data?.total ?? 0) / 20));
  return (
    <div>
      <PageHeader title="Retrieval inspector" description="See exactly how a question was answered: query rewriting, each retriever's results, fusion, reranking, context selection, generation and citation validation." />
      <div className="grid gap-6 xl:grid-cols-[24rem_1fr]">
        <Card>
          <CardHeader><CardTitle className="text-base">Test bench</CardTitle></CardHeader>
          <CardContent className="space-y-3">
            <Textarea aria-label="Test query" rows={3} placeholder="Run the retrieval pipeline (no generation) with any configuration…" value={query} onChange={(e) => setQuery(e.target.value)} />
            <ScopePicker kbIds={kbIds} docIds={docIds} onKbIds={setKbIds} onDocIds={setDocIds} />
            <RetrievalConfigForm value={cfg} onChange={setCfg} />
            <Button className="w-full" disabled={!query.trim() || test.isPending} onClick={() => test.mutate()}>{test.isPending ? <Loader2 className="size-4 animate-spin" /> : <Play className="size-4" />} Run pipeline</Button>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="flex-row items-center justify-between">
            <CardTitle className="text-base">Recent pipeline runs</CardTitle>
            <Select value={source} onValueChange={(v) => { setSource(v); setPage(1); }}>
              <SelectTrigger size="sm" className="w-32" aria-label="Source"><SelectValue /></SelectTrigger>
              <SelectContent>{["all", "chat", "search", "inspector", "eval", "agent", "report"].map((s) => <SelectItem key={s} value={s} className="capitalize">{s}</SelectItem>)}</SelectContent>
            </Select>
          </CardHeader>
          <CardContent className="overflow-x-auto">
            {list.isError ? <ErrorState error={list.error} /> : list.isPending ? <LoadingRows /> : !list.data.items.length ? <EmptyState icon={<FileSearch className="size-8" />} title="No pipeline runs yet" description="Ask a question in chat or use the test bench." /> : (
              <>
                <Table>
                  <TableHeader><TableRow><TableHead>Query</TableHead><TableHead>Source</TableHead><TableHead>Evidence</TableHead><TableHead className="text-right">Time</TableHead><TableHead>When</TableHead></TableRow></TableHeader>
                  <TableBody>
                    {list.data.items.map((x) => (
                      <TableRow key={x.id}>
                        <TableCell className="max-w-sm"><Link href={`/inspector/${x.id}`} className="line-clamp-2 font-medium hover:underline">{x.query}</Link></TableCell>
                        <TableCell><Badge variant="secondary">{x.source}</Badge></TableCell>
                        <TableCell><EvidenceBadge level={x.evidence_level} /></TableCell>
                        <TableCell className="text-right tabular-nums">{ms(x.total_ms)}</TableCell>
                        <TableCell className="text-muted-foreground">{relative(x.created_at)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                {pages > 1 && <div className="mt-3 flex justify-end gap-2"><Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button><Button variant="outline" size="sm" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</Button></div>}
              </>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
