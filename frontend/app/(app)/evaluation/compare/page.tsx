"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Trophy } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { ErrorState, LoadingRows, PageHeader } from "@/components/common";
import { fmtMetric, MetricLabel } from "@/components/metrics";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { EvalRun } from "@/types/api";

interface Cmp { runs: EvalRun[]; metrics: string[]; best: Record<string, string>; config_diff: Record<string, unknown[]>; questions: { question: string; runs: Record<string, { metrics: Record<string, number>; answer: string; error: string | null }> }[] }

function CompareRuns({ ids }: { ids: string }) {
  const q = useQuery({ queryKey: ["compare", ids], queryFn: () => api<Cmp>("/evaluations/compare", { query: { run_ids: ids } }), enabled: !!ids });
  if (q.isError) return <ErrorState error={q.error} />;
  if (q.isPending) return <LoadingRows rows={6} />;
  const c = q.data;
  return (
    <div className="space-y-6">
      <Card>
        <CardHeader><CardTitle className="text-base">Metrics</CardTitle></CardHeader>
        <CardContent className="overflow-x-auto">
          <Table>
            <TableHeader><TableRow><TableHead>Metric</TableHead>{c.runs.map((r) => <TableHead key={r.id} className="text-right"><Link href={`/evaluation/runs/${r.id}`} className="hover:underline">{r.name}</Link></TableHead>)}</TableRow></TableHeader>
            <TableBody>
              {c.metrics.map((m) => (
                <TableRow key={m}>
                  <TableCell><MetricLabel k={m} /></TableCell>
                  {c.runs.map((r) => (
                    <TableCell key={r.id} className={cn("text-right tabular-nums", c.best[m] === r.id && "font-semibold text-success")}>
                      {c.best[m] === r.id && <Trophy className="mr-1 inline size-3" />}{fmtMetric(m, r.metrics[m])}
                    </TableCell>
                  ))}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle className="text-base">Configuration differences</CardTitle></CardHeader>
        <CardContent className="overflow-x-auto">
          {Object.keys(c.config_diff).length === 0 ? <p className="text-sm text-muted-foreground">The configurations are identical.</p> : (
            <Table>
              <TableHeader><TableRow><TableHead>Setting</TableHead>{c.runs.map((r) => <TableHead key={r.id}>{r.name}</TableHead>)}</TableRow></TableHeader>
              <TableBody>{Object.entries(c.config_diff).map(([k, vals]) => <TableRow key={k}><TableCell className="font-mono text-xs">{k}</TableCell>{vals.map((v, i) => <TableCell key={i} className="text-xs">{JSON.stringify(v)}</TableCell>)}</TableRow>)}</TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle className="text-base">Per question (hit@5 · faithfulness · fact recall)</CardTitle></CardHeader>
        <CardContent className="overflow-x-auto">
          <Table>
            <TableHeader><TableRow><TableHead>Question</TableHead>{c.runs.map((r) => <TableHead key={r.id} className="text-right">{r.name}</TableHead>)}</TableRow></TableHeader>
            <TableBody>
              {c.questions.map((q_) => (
                <TableRow key={q_.question}>
                  <TableCell className="max-w-sm">{q_.question}</TableCell>
                  {c.runs.map((r) => { const m = q_.runs[r.id]?.metrics ?? {}; return <TableCell key={r.id} className="text-right text-xs tabular-nums">{q_.runs[r.id]?.error ? <span className="text-destructive">error</span> : `${fmtMetric("hit@5", m["hit@5"])} · ${fmtMetric("faithfulness", m.faithfulness)} · ${fmtMetric("fact_recall", m.fact_recall)}`}</TableCell>; })}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
}

function Inner() {
  const sp = useSearchParams();
  return <CompareRuns ids={sp.get("runs") ?? ""} />;
}

export default function ComparePage() {
  return (
    <div>
      <Link href="/evaluation" className="mb-2 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="size-4" /> Evaluation lab</Link>
      <PageHeader title="Compare evaluation runs" description="Best value per metric is highlighted (lower is better for latency and hallucination indicators)." />
      <Suspense fallback={<LoadingRows rows={6} />}><Inner /></Suspense>
    </div>
  );
}
