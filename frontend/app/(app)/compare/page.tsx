"use client";

import { GitCompareArrows, Loader2 } from "lucide-react";
import { useState } from "react";

import { AgentSteps, CitedOutput, RunControls, RunHistory, useRun, useStartRun } from "@/components/agents";
import { EmptyState, MultiPicker, PageHeader, useAllDocuments } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useAuth } from "@/lib/auth";
import { pct } from "@/lib/format";
import { cn } from "@/lib/utils";

type Change = { type: string; op: string; before: string; after: string; context: string };
type Aligned = { a: { chunk_id: string; section: string | null; content: string }; b: { chunk_id: string; section: string | null; content: string }; similarity: number; changes: Change[] };

const TYPE_STYLE: Record<string, string> = {
  number: "border-primary/30 bg-primary/8 text-primary", date: "border-chart-5/40 text-[var(--chart-5)]",
  removed: "border-destructive/30 bg-destructive/8 text-destructive", added: "border-success/30 bg-success/10 text-success", text: "",
};

function Mark({ text, terms, cls }: { text: string; terms: string[]; cls: string }) {
  const t = terms.filter((x) => x && x.length > 0).sort((a, b) => b.length - a.length);
  if (!t.length) return <>{text}</>;
  const re = new RegExp(`(${t.map((x) => x.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "g");
  return <>{text.split(re).map((p, i) => (t.includes(p) ? <mark key={i} className={cn("rounded px-0.5", cls)}>{p}</mark> : p))}</>;
}

export default function ComparePage() {
  const { canWrite } = useAuth();
  const docs = useAllDocuments();
  const [sel, setSel] = useState<string[]>([]);
  const [focus, setFocus] = useState("");
  const [runId, setRunId] = useState<string | null>(null);
  const start = useStartRun((r) => setRunId(r.id));
  const run = useRun(runId);
  const out = run.data?.output;
  const names = Object.fromEntries((docs.data ?? []).map((d) => [d.id, d.title]));
  return (
    <div>
      <PageHeader title="Document comparison" description="Aligns sections across 2–4 documents, detects changed numbers, dates and clauses deterministically, then (with an LLM) explains similarities, differences and contradictions with citations." />
      <div className="grid gap-6 lg:grid-cols-[20rem_1fr]">
        <div className="space-y-4">
          <Card>
            <CardContent className="space-y-3 pt-6">
              <MultiPicker label="Documents" items={docs.data ?? []} selected={sel} onChange={setSel} max={4} emptyText="No processed documents"
                render={(d) => <span className="block min-w-0"><span className="block truncate">{d.title}</span><span className="block truncate text-xs text-muted-foreground">{d.file_name}</span></span>} />
              {sel.length > 0 && <ol className="list-decimal space-y-0.5 pl-5 text-sm">{sel.map((id, i) => <li key={id}>{names[id]}{i === 0 && <span className="text-xs text-muted-foreground"> (baseline)</span>}</li>)}</ol>}
              <Input aria-label="Focus" placeholder="Optional focus, e.g. payment terms" value={focus} onChange={(e) => setFocus(e.target.value)} />
              <Button className="w-full" disabled={!canWrite || sel.length < 2 || start.isPending} onClick={() => start.mutate({ kind: "comparison", document_ids: sel, focus: focus || null })}>
                {start.isPending ? <Loader2 className="size-4 animate-spin" /> : <GitCompareArrows className="size-4" />} Compare {sel.length >= 2 ? sel.length : ""} documents
              </Button>
            </CardContent>
          </Card>
          <div><p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">History</p>
            <RunHistory kind="comparison" selected={runId} onSelect={setRunId} describe={(r) => (r.input?.document_ids ?? []).map((d: string) => names[d] ?? "document").join(" vs ")} /></div>
        </div>
        <div className="min-w-0 space-y-4">
          {!run.data ? <EmptyState icon={<GitCompareArrows className="size-8" />} title="Select documents to compare" description="Contract versions, policy revisions or competing reports work best." /> : run.data.status !== "completed" ? (
            <Card><CardHeader className="flex-row justify-between"><CardTitle className="text-base">Comparing…</CardTitle><RunControls run={run.data} onDeleted={() => setRunId(null)} /></CardHeader><CardContent><AgentSteps run={run.data} /></CardContent></Card>
          ) : (
            <Tabs defaultValue="summary">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <TabsList><TabsTrigger value="summary">Summary</TabsTrigger><TabsTrigger value="side">Side by side</TabsTrigger><TabsTrigger value="changes">All changes</TabsTrigger></TabsList>
                <RunControls run={run.data} onDeleted={() => setRunId(null)} />
              </div>
              <TabsContent value="summary" className="mt-4"><CitedOutput markdown={out?.summary_markdown ?? ""} sources={out?.sources ?? []} /></TabsContent>
              <TabsContent value="side" className="mt-4 space-y-6">
                {out?.pairs?.map((p: { a: { title: string }; b: { title: string }; aligned_sections: Aligned[]; only_in_a: { section: string; content: string }[]; only_in_b: { section: string; content: string }[] }, pi: number) => (
                  <div key={pi} className="space-y-3">
                    <div className="grid grid-cols-2 gap-3 text-sm font-medium"><span className="truncate">{p.a.title}</span><span className="truncate">{p.b.title}</span></div>
                    {p.aligned_sections.map((s, i) => {
                      const before = s.changes.map((c) => c.before);
                      const after = s.changes.map((c) => c.after);
                      return (
                        <div key={i} className={cn("rounded-xl border bg-card", s.similarity >= 0.999 && "opacity-60")}>
                          <div className="flex items-center justify-between border-b px-3 py-1.5 text-xs text-muted-foreground">
                            <span className="truncate">{(s.a.section ?? s.b.section ?? "Untitled").split(" › ").pop()}</span>
                            <span>{s.similarity >= 0.999 ? "identical" : `${pct(s.similarity)} similar · ${s.changes.length} change(s)`}</span>
                          </div>
                          <div className="grid gap-0 sm:grid-cols-2 sm:divide-x">
                            <p className="whitespace-pre-wrap p-3 text-sm"><Mark text={s.a.content} terms={before} cls="bg-destructive/15" /></p>
                            <p className="whitespace-pre-wrap border-t p-3 text-sm sm:border-t-0"><Mark text={s.b.content} terms={after} cls="bg-success/20" /></p>
                          </div>
                        </div>
                      );
                    })}
                    {(p.only_in_a.length > 0 || p.only_in_b.length > 0) && (
                      <div className="grid gap-3 sm:grid-cols-2">
                        <div className="space-y-2">{p.only_in_a.map((x, i) => <div key={i} className="rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm"><Badge variant="outline" className="mb-1">only in A</Badge><p className="whitespace-pre-wrap">{x.content}</p></div>)}</div>
                        <div className="space-y-2">{p.only_in_b.map((x, i) => <div key={i} className="rounded-lg border border-success/30 bg-success/5 p-3 text-sm"><Badge variant="outline" className="mb-1">only in B</Badge><p className="whitespace-pre-wrap">{x.content}</p></div>)}</div>
                      </div>
                    )}
                  </div>
                ))}
              </TabsContent>
              <TabsContent value="changes" className="mt-4">
                {out?.pairs?.map((p: { a: { title: string }; b: { title: string }; change_counts: Record<string, number>; changes: (Change & { section: string })[] }, pi: number) => (
                  <Card key={pi} className="mb-4">
                    <CardHeader><CardTitle className="text-sm">{p.a.title} → {p.b.title} <span className="ml-2 font-normal text-muted-foreground">{Object.entries(p.change_counts).map(([k, v]) => `${v} ${k}`).join(" · ")}</span></CardTitle></CardHeader>
                    <CardContent className="overflow-x-auto">
                      <table className="w-full text-sm">
                        <thead><tr className="text-left text-xs text-muted-foreground"><th className="py-1 pr-2">Section</th><th className="pr-2">Type</th><th className="pr-2">Before</th><th>After</th></tr></thead>
                        <tbody className="divide-y">
                          {p.changes.map((c, i) => (
                            <tr key={i} className="align-top">
                              <td className="py-1.5 pr-2 text-muted-foreground">{(c.section ?? "").split(" › ").pop()}</td>
                              <td className="pr-2"><Badge variant="outline" className={TYPE_STYLE[c.type]}>{c.type}</Badge></td>
                              <td className="pr-2 text-destructive/90">{c.before || "—"}</td>
                              <td className="text-success">{c.after || "—"}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </CardContent>
                  </Card>
                ))}
              </TabsContent>
            </Tabs>
          )}
        </div>
      </div>
    </div>
  );
}
