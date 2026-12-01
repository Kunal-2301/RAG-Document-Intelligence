"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, GitCompareArrows, Trophy } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { ErrorState, LoadingRows, PageHeader, StatusBadge } from "@/components/common";
import { fmtMetric, MetricLabel } from "@/components/metrics";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { Experiment } from "@/types/api";

const KEYS = ["composite", "hit@5", "mrr", "ndcg@5", "faithfulness", "fact_recall", "citation_validity", "latency_ms"];
const CHART = ["hit@5", "mrr", "ndcg@5", "faithfulness", "fact_recall"];
const COLORS = ["var(--chart-1)", "var(--chart-2)", "var(--chart-3)", "var(--chart-4)", "var(--chart-5)"];

export default function ExperimentPage() {
  const { id } = useParams<{ id: string }>();
  const q = useQuery({ queryKey: ["experiment", id], queryFn: () => api<Experiment>(`/experiments/${id}`), refetchInterval: (s) => (s.state.data?.status === "running" ? 2000 : false) });
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (q.isPending) return <LoadingRows rows={6} />;
  const e = q.data;
  const ranked = [...e.runs].sort((a, b) => (b.metrics.composite ?? -1) - (a.metrics.composite ?? -1));
  const chart = CHART.map((k) => ({ metric: k, ...Object.fromEntries(e.runs.map((r) => [r.name, r.metrics[k] ?? 0])) }));
  return (
    <div>
      <Link href="/experiments" className="mb-2 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="size-4" /> Experiments</Link>
      <PageHeader title={e.name} description={`Ranked by composite = mean of ${e.ranking_components.join(", ")}.`}
        actions={<><StatusBadge status={e.status} /><Button asChild variant="outline" size="sm" disabled={e.runs.length < 2}><Link href={`/evaluation/compare?runs=${e.runs.map((r) => r.id).join(",")}`}><GitCompareArrows className="size-4" /> Detailed comparison</Link></Button></>} />
      <div className="space-y-6">
        <Card>
          <CardHeader><CardTitle className="text-base">Leaderboard</CardTitle></CardHeader>
          <CardContent className="overflow-x-auto">
            <Table>
              <TableHeader><TableRow><TableHead>Configuration</TableHead><TableHead>Status</TableHead>{KEYS.map((k) => <TableHead key={k} className="text-right"><MetricLabel k={k} /></TableHead>)}</TableRow></TableHeader>
              <TableBody>
                {ranked.map((r) => (
                  <TableRow key={r.id} className={cn(r.id === e.best_run_id && "bg-success/5")}>
                    <TableCell><Link href={`/evaluation/runs/${r.id}`} className="font-medium hover:underline">{r.id === e.best_run_id && <Trophy className="mr-1 inline size-3.5 text-success" />}{r.name}</Link></TableCell>
                    <TableCell>{["queued", "running"].includes(r.status) ? <div className="w-24"><Progress value={r.progress * 100} /></div> : <StatusBadge status={r.status} />}</TableCell>
                    {KEYS.map((k) => <TableCell key={k} className="text-right tabular-nums">{fmtMetric(k, r.metrics[k])}</TableCell>)}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
        {e.status === "completed" && (
          <Card>
            <CardHeader><CardTitle className="text-base">Metrics by configuration</CardTitle></CardHeader>
            <CardContent className="h-72">
              <ResponsiveContainer>
                <BarChart data={chart}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                  <XAxis dataKey="metric" tick={{ fontSize: 11, stroke: "var(--muted-foreground)" }} />
                  <YAxis domain={[0, 1]} tick={{ fontSize: 11, stroke: "var(--muted-foreground)" }} width={34} />
                  <Tooltip contentStyle={{ background: "var(--popover)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12 }} formatter={(v) => Number(v).toFixed(3)} />
                  <Legend wrapperStyle={{ fontSize: 12 }} />
                  {e.runs.map((r, i) => <Bar key={r.id} dataKey={r.name} fill={COLORS[i % COLORS.length]} radius={[3, 3, 0, 0]} />)}
                </BarChart>
              </ResponsiveContainer>
            </CardContent>
          </Card>
        )}
      </div>
    </div>
  );
}
