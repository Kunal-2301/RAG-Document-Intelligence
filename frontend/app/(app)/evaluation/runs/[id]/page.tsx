"use client";

import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, FileSearch, Square, Trash2 } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { toast } from "sonner";

import { ConfirmAction, ErrorState, LoadingRows, PageHeader, StatusBadge } from "@/components/common";
import { fmtMetric, MetricGrid, MetricLabel } from "@/components/metrics";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { usePolled } from "@/hooks/use-live";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { dateTime, errorMessage, ms } from "@/lib/format";
import type { EvalRun } from "@/types/api";

const COLS = ["hit@5", "mrr", "ndcg@5", "faithfulness", "fact_recall", "citation_validity"];

export default function RunPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const qc = useQueryClient();
  const { canWrite } = useAuth();
  const q = usePolled<EvalRun>(["eval-run", id], `/evaluations/runs/${id}`, 2000);
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (q.isPending) return <LoadingRows rows={8} />;
  const r = q.data;
  const running = ["queued", "running"].includes(r.status);
  return (
    <div>
      <Link href="/evaluation" className="mb-2 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="size-4" /> Evaluation lab</Link>
      <PageHeader title={r.name} description={`${r.question_count} questions · ${r.failure_count} failed · started ${dateTime(r.started_at)}${r.metrics.total_ms ? ` · ${ms(r.metrics.total_ms)}` : ""}`}
        actions={<>
          <StatusBadge status={r.status} progress={r.progress} />
          {canWrite && running && <Button variant="outline" size="sm" onClick={() => api(`/evaluations/runs/${id}/cancel`, { method: "POST" }).then(() => q.refetch()).catch((e) => toast.error(errorMessage(e)))}><Square className="size-4" /> Cancel</Button>}
          {canWrite && <ConfirmAction trigger={<Button variant="ghost" size="icon-sm" aria-label="Delete run"><Trash2 className="size-4" /></Button>} title="Delete this run?" description="Its results are removed."
            onConfirm={async () => { await api(`/evaluations/runs/${id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["eval-runs"] }); router.replace("/evaluation"); }} />}
        </>} />
      {running && <Progress className="mb-4" value={r.progress * 100} />}
      {r.error && <p role="alert" className="mb-4 text-sm text-destructive">{r.error}</p>}
      <div className="space-y-6">
        {Object.keys(r.metrics).length > 0 && <MetricGrid metrics={r.metrics} />}
        <Card>
          <CardHeader><CardTitle className="text-base">Configuration snapshot</CardTitle></CardHeader>
          <CardContent className="grid gap-4 text-sm md:grid-cols-3">
            <div><p className="text-xs text-muted-foreground">Answer model</p><p>{r.config.answer_model}</p><p className="mt-2 text-xs text-muted-foreground">Embedding</p><p>{r.config.embedding?.model} ({r.config.embedding?.dim}d)</p><p className="mt-2 text-xs text-muted-foreground">Reranker</p><p>{r.config.reranker?.model ?? "disabled"}</p></div>
            <div><p className="text-xs text-muted-foreground">Retrieval</p><pre className="max-h-48 overflow-auto rounded bg-muted p-2 text-xs">{JSON.stringify(r.config.retrieval, null, 1)}</pre></div>
            <div><p className="text-xs text-muted-foreground">Chunking</p><pre className="max-h-48 overflow-auto rounded bg-muted p-2 text-xs">{JSON.stringify(r.config.chunking, null, 1)}</pre></div>
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle className="text-base">Per-question results</CardTitle></CardHeader>
          <CardContent className="overflow-x-auto">
            <Table>
              <TableHeader><TableRow><TableHead>Question</TableHead>{COLS.map((c) => <TableHead key={c} className="text-right"><MetricLabel k={c} /></TableHead>)}<TableHead className="text-right">Latency</TableHead><TableHead /></TableRow></TableHeader>
              <TableBody>
                {r.results?.map((x) => (
                  <TableRow key={x.id} className="align-top">
                    <TableCell className="max-w-md">
                      <p className="font-medium">{x.question}</p>
                      {x.error ? <p className="text-xs text-destructive">{x.error}</p> : <details className="text-xs text-muted-foreground"><summary className="cursor-pointer">Answer</summary><p className="mt-1 whitespace-pre-wrap">{x.answer}</p></details>}
                    </TableCell>
                    {COLS.map((c) => <TableCell key={c} className="text-right tabular-nums">{fmtMetric(c, x.metrics[c])}</TableCell>)}
                    <TableCell className="text-right tabular-nums">{ms(x.latency_ms)}</TableCell>
                    <TableCell>{x.retrieval_execution_id && <Button asChild variant="ghost" size="icon-sm" aria-label="Inspect retrieval"><Link href={`/inspector/${x.retrieval_execution_id}`}><FileSearch className="size-4" /></Link></Button>}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
