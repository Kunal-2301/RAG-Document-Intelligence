"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { EmptyState, ErrorState, LoadingRows, StatCard } from "@/components/common";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api } from "@/lib/api";
import { useWorkspaceId } from "@/lib/auth";
import { bytes, ms, pct, relative } from "@/lib/format";
import type { JsonObject } from "@/types/api";

const COLORS = ["var(--chart-1)", "var(--chart-2)", "var(--chart-3)", "var(--chart-4)", "var(--chart-5)", "oklch(0.6 0.05 260)"];
const STATUS_COLORS: Record<string, string> = { completed: "var(--success)", failed: "var(--destructive)", cancelled: "oklch(0.7 0.01 260)" };

function ChartCard({ title, children, empty }: { title: string; children: React.ReactNode; empty?: boolean }) {
  return (
    <Card>
      <CardHeader><CardTitle className="text-sm font-medium">{title}</CardTitle></CardHeader>
      <CardContent className="h-56">
        {empty ? <div className="flex h-full items-center justify-center text-sm text-muted-foreground">No data in this period</div> : children}
      </CardContent>
    </Card>
  );
}

const axis = { fontSize: 11, stroke: "var(--muted-foreground)" };
const tip = { contentStyle: { background: "var(--popover)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12 } };

export function AnalyticsView({ kbId }: { kbId?: string }) {
  const ws = useWorkspaceId();
  const [days, setDays] = useState(30);
  const q = useQuery({ queryKey: ["analytics", ws, kbId, days], queryFn: () => api<JsonObject>("/analytics/overview", { query: { workspace_id: ws, days, knowledge_base_id: kbId } }) });
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (q.isPending) return <LoadingRows rows={6} />;
  const d = q.data;
  const t = d.totals;
  const short = (s: string) => s.slice(5);
  return (
    <div className="space-y-4">
      <div className="flex justify-end">
        <Select value={String(days)} onValueChange={(v) => setDays(Number(v))}>
          <SelectTrigger className="w-36" aria-label="Period"><SelectValue /></SelectTrigger>
          <SelectContent>{[7, 30, 90, 365].map((n) => <SelectItem key={n} value={String(n)}>Last {n} days</SelectItem>)}</SelectContent>
        </Select>
      </div>
      {t.documents === 0 ? <EmptyState title="No documents yet" description="Analytics are computed from real processing records and appear once documents are uploaded." /> : (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
            <StatCard label="Documents" value={t.documents} hint={`${t.processing} processing`} />
            <StatCard label="Processed" value={t.processed} hint={`${t.failed} failed`} />
            <StatCard label="Success rate" value={pct(t.ingestion_success_rate, 1)} />
            <StatCard label="Pages · chunks" value={`${t.pages} · ${t.chunks}`} />
            <StatCard label="Avg processing" value={ms(t.avg_processing_ms)} hint={`p95 ${ms(t.p95_processing_ms)}`} />
            <StatCard label="Storage" value={bytes(t.storage_bytes)} />
          </div>
          <div className="grid gap-4 lg:grid-cols-2">
            <ChartCard title="Documents uploaded over time" empty={!d.uploads_over_time.some((x: JsonObject) => x.uploads)}>
              <ResponsiveContainer>
                <BarChart data={d.uploads_over_time}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                  <XAxis dataKey="day" tickFormatter={short} tick={axis} minTickGap={16} />
                  <YAxis allowDecimals={false} tick={axis} width={30} />
                  <Tooltip {...tip} />
                  <Bar dataKey="uploads" name="Uploaded" fill="var(--chart-1)" radius={[3, 3, 0, 0]} />
                  <Bar dataKey="failed" name="Failed" fill="var(--destructive)" radius={[3, 3, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>
            <ChartCard title="Processing status">
              <ResponsiveContainer>
                <PieChart>
                  <Pie data={d.by_status} dataKey="count" nameKey="status" innerRadius={50} outerRadius={80} paddingAngle={2}>
                    {d.by_status.map((s: JsonObject, i: number) => <Cell key={s.status} fill={STATUS_COLORS[s.status] ?? COLORS[i % COLORS.length]} />)}
                  </Pie>
                  <Tooltip {...tip} />
                  <Legend wrapperStyle={{ fontSize: 12 }} />
                </PieChart>
              </ResponsiveContainer>
            </ChartCard>
            <ChartCard title="File types">
              <ResponsiveContainer>
                <BarChart data={d.by_type} layout="vertical">
                  <XAxis type="number" allowDecimals={false} tick={axis} />
                  <YAxis type="category" dataKey="file_type" tick={axis} width={50} tickFormatter={(s) => s.toUpperCase()} />
                  <Tooltip {...tip} />
                  <Bar dataKey="count" name="Documents" fill="var(--chart-2)" radius={[0, 3, 3, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>
            <ChartCard title="Processing latency (per day)" empty={!d.processing_latency.length}>
              <ResponsiveContainer>
                <LineChart data={d.processing_latency}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                  <XAxis dataKey="day" tickFormatter={short} tick={axis} />
                  <YAxis tick={axis} width={50} tickFormatter={(v) => ms(v)} />
                  <Tooltip {...tip} formatter={(v) => ms(Number(v))} />
                  <Line type="monotone" dataKey="avg_ms" name="Average" stroke="var(--chart-1)" strokeWidth={2} dot={false} />
                  <Line type="monotone" dataKey="p95_ms" name="p95" stroke="var(--chart-4)" strokeWidth={2} dot={false} />
                  <Legend wrapperStyle={{ fontSize: 12 }} />
                </LineChart>
              </ResponsiveContainer>
            </ChartCard>
            <ChartCard title="Average time per ingestion stage" empty={!d.stage_latency.length}>
              <ResponsiveContainer>
                <BarChart data={d.stage_latency}>
                  <XAxis dataKey="stage" tick={axis} />
                  <YAxis tick={axis} width={50} tickFormatter={(v) => ms(v)} />
                  <Tooltip {...tip} formatter={(v) => ms(Number(v))} />
                  <Bar dataKey="avg_ms" name="Avg" fill="var(--chart-3)" radius={[3, 3, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>
            {!kbId && (
              <ChartCard title="Knowledge base size (chunks)">
                <ResponsiveContainer>
                  <BarChart data={d.knowledge_bases}>
                    <XAxis dataKey="name" tick={axis} interval={0} tickFormatter={(s: string) => (s.length > 14 ? `${s.slice(0, 13)}…` : s)} />
                    <YAxis tick={axis} width={40} />
                    <Tooltip {...tip} />
                    <Bar dataKey="chunks" name="Chunks" fill="var(--chart-5)" radius={[3, 3, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </ChartCard>
            )}
            <ChartCard title="Queries per day" empty={!d.queries_over_time.length}>
              <ResponsiveContainer>
                <BarChart data={d.queries_over_time}>
                  <XAxis dataKey="day" tickFormatter={short} tick={axis} />
                  <YAxis allowDecimals={false} tick={axis} width={30} />
                  <Tooltip {...tip} />
                  <Bar dataKey="queries" name="Queries" fill="var(--chart-1)" radius={[3, 3, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>
            <ChartCard title="Answer evidence quality" empty={!d.evidence_quality.length}>
              <ResponsiveContainer>
                <BarChart data={d.evidence_quality}>
                  <XAxis dataKey="level" tick={axis} />
                  <YAxis allowDecimals={false} tick={axis} width={30} />
                  <Tooltip {...tip} />
                  <Bar dataKey="count" name="Answers" radius={[3, 3, 0, 0]}>
                    {d.evidence_quality.map((e: JsonObject) => <Cell key={e.level} fill={{ strong: "var(--success)", moderate: "var(--chart-1)", weak: "var(--warning)", insufficient: "var(--destructive)" }[e.level as string] ?? "var(--chart-2)"} />)}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>
          </div>
          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader><CardTitle className="text-sm font-medium">Model usage &amp; cost</CardTitle></CardHeader>
              <CardContent className="overflow-x-auto">
                {d.usage.length === 0 ? <p className="text-sm text-muted-foreground">No model calls recorded in this period.</p> : (
                  <Table>
                    <TableHeader><TableRow><TableHead>Kind</TableHead><TableHead>Model</TableHead><TableHead className="text-right">Calls</TableHead><TableHead className="text-right">Tokens in/out</TableHead><TableHead className="text-right">Avg latency</TableHead><TableHead className="text-right">Cost</TableHead></TableRow></TableHeader>
                    <TableBody>
                      {d.usage.map((u: JsonObject, i: number) => (
                        <TableRow key={i}>
                          <TableCell>{u.kind}</TableCell>
                          <TableCell className="max-w-40 truncate">{u.provider}:{u.model}</TableCell>
                          <TableCell className="text-right tabular-nums">{u.calls}{u.errors ? <span className="text-destructive"> ({u.errors} err)</span> : null}</TableCell>
                          <TableCell className="text-right tabular-nums">{(u.input_tokens ?? 0).toLocaleString()} / {(u.output_tokens ?? 0).toLocaleString()}</TableCell>
                          <TableCell className="text-right tabular-nums">{ms(u.avg_latency_ms)}</TableCell>
                          <TableCell className="text-right tabular-nums">{u.cost_usd != null ? `$${Number(u.cost_usd).toFixed(4)}` : "not priced"}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle className="text-sm font-medium">Recent ingestion failures</CardTitle></CardHeader>
              <CardContent>
                {d.recent_failures.length === 0 ? <p className="text-sm text-muted-foreground">No failed documents.</p> : (
                  <ul className="divide-y">
                    {d.recent_failures.map((f: JsonObject) => (
                      <li key={f.id} className="py-2 text-sm">
                        <Link href={`/documents/${f.id}`} className="font-medium hover:underline">{f.title}</Link>
                        <span className="ml-2 text-xs text-muted-foreground">{relative(f.updated_at)}</span>
                        <p className="truncate text-xs text-destructive" title={f.error}>{f.error}</p>
                      </li>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
