"use client";

import { Bot, Loader2, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { useQueryClient } from "@tanstack/react-query";

import { AgentSteps, CitedOutput, RunControls, RunHistory, useRun, useStartRun } from "@/components/agents";
import { EmptyState, EvidenceBadge, PageHeader, ScopePicker } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { errorMessage } from "@/lib/format";
import type { AgentRun, EvidenceLevel } from "@/types/api";

function Approval({ run }: { run: AgentRun }) {
  const qc = useQueryClient();
  const [subs, setSubs] = useState<string[]>(run.output?.sub_questions ?? []);
  const [busy, setBusy] = useState(false);
  return (
    <Card className="border-warning/40">
      <CardHeader><CardTitle className="text-base">Review the research plan</CardTitle></CardHeader>
      <CardContent className="space-y-2">
        <p className="text-sm text-muted-foreground">The agent proposes these sub-questions. Edit, remove or add before it starts retrieving evidence.</p>
        {subs.map((s, i) => (
          <div key={i} className="flex gap-2">
            <Input aria-label={`Sub-question ${i + 1}`} value={s} onChange={(e) => setSubs(subs.map((x, j) => (j === i ? e.target.value : x)))} />
            <Button variant="ghost" size="icon" aria-label="Remove" onClick={() => setSubs(subs.filter((_, j) => j !== i))}><Trash2 className="size-4" /></Button>
          </div>
        ))}
        <div className="flex gap-2">
          <Button variant="outline" size="sm" disabled={subs.length >= 8} onClick={() => setSubs([...subs, ""])}><Plus className="size-4" /> Add</Button>
          <Button size="sm" disabled={busy || !subs.some((s) => s.trim())} onClick={async () => {
            setBusy(true);
            try { await api(`/intelligence/runs/${run.id}/approve`, { json: { sub_questions: subs.filter((s) => s.trim()) } }); qc.invalidateQueries({ queryKey: ["agent-run", run.id] }); }
            catch (e) { toast.error(errorMessage(e)); } finally { setBusy(false); }
          }}>{busy && <Loader2 className="size-4 animate-spin" />} Approve &amp; run</Button>
        </div>
      </CardContent>
    </Card>
  );
}

export default function ResearchPage() {
  const { canWrite } = useAuth();
  const [question, setQuestion] = useState("");
  const [kbIds, setKbIds] = useState<string[]>([]);
  const [docIds, setDocIds] = useState<string[]>([]);
  const [approval, setApproval] = useState(true);
  const [runId, setRunId] = useState<string | null>(null);
  const start = useStartRun((r) => setRunId(r.id));
  const run = useRun(runId);
  const out = run.data?.output;
  return (
    <div>
      <PageHeader title="Research workspace" description="A LangGraph research agent plans sub-questions, gathers cited evidence across documents, fills gaps (bounded), writes a report and verifies it." />
      <div className="grid gap-6 lg:grid-cols-[20rem_1fr]">
        <div className="space-y-4">
          <Card>
            <CardContent className="space-y-3 pt-6">
              <Textarea aria-label="Research question" rows={4} placeholder="e.g. What are the main operational risks and what is being done about them?" value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={2000} />
              <ScopePicker kbIds={kbIds} docIds={docIds} onKbIds={setKbIds} onDocIds={setDocIds} />
              <label className="flex items-center justify-between text-sm">Review plan before running <Switch checked={approval} onCheckedChange={setApproval} aria-label="Require approval" /></label>
              <Button className="w-full" disabled={!canWrite || question.trim().length < 5 || start.isPending} onClick={() => start.mutate({ kind: "research", question, knowledge_base_ids: kbIds, document_ids: docIds, require_approval: approval })}>
                {start.isPending ? <Loader2 className="size-4 animate-spin" /> : <Bot className="size-4" />} Start research
              </Button>
            </CardContent>
          </Card>
          <div><p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">History</p><RunHistory kind="research" selected={runId} onSelect={setRunId} describe={(r) => r.input?.params?.question ?? "Research"} /></div>
        </div>
        <div className="min-w-0 space-y-4">
          {!run.data ? <EmptyState icon={<Bot className="size-8" />} title="No research selected" description="Ask a question that needs evidence from several documents." /> : (
            <>
              <Card>
                <CardHeader className="flex-row items-start justify-between gap-3">
                  <CardTitle className="text-base">{run.data.input?.params?.question}</CardTitle>
                  <RunControls run={run.data} onDeleted={() => setRunId(null)} />
                </CardHeader>
                <CardContent><AgentSteps run={run.data} /></CardContent>
              </Card>
              {run.data.status === "awaiting_approval" && <Approval key={run.data.id} run={run.data} />}
              {run.data.status === "completed" && out && (
                <>
                  {out.verification && (
                    <div className="flex flex-wrap items-center gap-2 text-sm">
                      <Badge variant="secondary">mode: {out.mode}</Badge>
                      <Badge variant={out.verification.recommendation === "accept" ? "secondary" : "outline"}>verification: {out.verification.recommendation}</Badge>
                      {out.verification.reasons?.map((r: string) => <span key={r} className="text-xs text-muted-foreground">{r}</span>)}
                    </div>
                  )}
                  <CitedOutput markdown={out.report_markdown} sources={out.sources ?? []} />
                  <Card>
                    <CardHeader><CardTitle className="text-base">Findings per sub-question</CardTitle></CardHeader>
                    <CardContent className="space-y-2">
                      {out.findings?.map((f: { question: string; evidence: EvidenceLevel; sources: number[] }, i: number) => (
                        <div key={i} className="flex flex-wrap items-center justify-between gap-2 rounded-md border p-2 text-sm">
                          <span className="min-w-0 flex-1">{f.question}</span>
                          <span className="flex items-center gap-2"><EvidenceBadge level={f.evidence} /><span className="text-xs text-muted-foreground">{f.sources.length} sources</span></span>
                        </div>
                      ))}
                      {out.gaps?.length > 0 && <p className="text-sm text-muted-foreground">Information gaps: {out.gaps.join("; ")}</p>}
                    </CardContent>
                  </Card>
                </>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
