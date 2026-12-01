"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Circle, Loader2, Square, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { ConfirmAction, EmptyState, StatusBadge } from "@/components/common";
import { CitationSheet, Markdown, SourceList, type CitationLike } from "@/components/markdown";
import { Button } from "@/components/ui/button";
import { usePolled } from "@/hooks/use-live";
import { api } from "@/lib/api";
import { useWorkspaceId } from "@/lib/auth";
import { errorMessage, relative } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { AgentRun, Paged, SourceRef } from "@/types/api";

export const NODE_LABELS: Record<string, string> = {
  plan: "Plan sub-questions", research: "Retrieve & answer", assess_gaps: "Assess evidence gaps", synthesize: "Synthesize report",
  verify: "Verify claims", finalize: "Finalize", load: "Load documents", analyze_structure: "Analyze structure", classify: "Classify type",
  summarize: "Summarize", suggest_queries: "Suggest questions", gather: "Gather content", validate_citations: "Validate citations",
  align_and_diff: "Align sections & diff", analyze: "Analyze differences", gather_evidence: "Retrieve evidence per field",
  extract: "Extract fields", validate: "Validate schema & citations", extract_events: "Extract dated events", refine: "Refine events",
};

export function useRun(runId: string | null) {
  const qc = useQueryClient();
  const q = usePolled<AgentRun>(["agent-run", runId], runId ? `/intelligence/runs/${runId}` : null, 1200);
  const status = q.data?.status;
  useEffect(() => {
    // keep the history list in sync as soon as the selected run changes state
    if (status) qc.invalidateQueries({ queryKey: ["agent-runs"] });
  }, [status, qc]);
  return q;
}

export function useStartRun(onStarted: (r: AgentRun) => void) {
  const ws = useWorkspaceId();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: Record<string, unknown>) => api<AgentRun>("/intelligence/runs", { json: { workspace_id: ws, ...body } }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["agent-runs"] }); onStarted(r); },
    onError: (e) => toast.error(errorMessage(e)),
  });
}

export function AgentSteps({ run }: { run: AgentRun }) {
  const steps = (run.steps ?? []).filter((s) => s.node !== "log");
  const logs = (run.steps ?? []).filter((s) => s.node === "log");
  const running = run.status === "running" || run.status === "queued";
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2"><StatusBadge status={run.status} /><span className="text-xs text-muted-foreground">started {relative(run.created_at)}</span></div>
      <ol className="space-y-1.5 text-sm">
        {steps.map((s, i) => (
          <li key={i} className="flex items-start gap-2"><CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" /><span>{NODE_LABELS[s.node] ?? s.node}</span></li>
        ))}
        {running && <li className="flex items-center gap-2 text-muted-foreground"><Loader2 className="size-4 animate-spin" /> Working…</li>}
        {run.status === "awaiting_approval" && <li className="flex items-center gap-2 text-muted-foreground"><Circle className="size-4" /> Waiting for your approval</li>}
      </ol>
      {logs.length > 0 && <ul className="max-h-32 overflow-y-auto border-l pl-3 text-xs text-muted-foreground">{logs.map((l, i) => <li key={i}>{l.message}</li>)}</ul>}
      {run.error && <p className="text-sm text-destructive">{run.error}</p>}
    </div>
  );
}

export function RunControls({ run, onDeleted }: { run: AgentRun; onDeleted: () => void }) {
  const qc = useQueryClient();
  return (
    <div className="flex gap-2">
      {["queued", "running", "awaiting_approval"].includes(run.status) && (
        <Button variant="outline" size="sm" onClick={async () => {
          try { await api(`/intelligence/runs/${run.id}/cancel`, { method: "POST" }); qc.invalidateQueries({ queryKey: ["agent-run", run.id] }); } catch (e) { toast.error(errorMessage(e)); }
        }}><Square className="size-4" /> Cancel</Button>
      )}
      <ConfirmAction trigger={<Button variant="ghost" size="sm"><Trash2 className="size-4" /> Delete</Button>} title="Delete this run?" description="Its results are removed."
        onConfirm={async () => { await api(`/intelligence/runs/${run.id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["agent-runs"] }); onDeleted(); }} />
    </div>
  );
}

export function RunHistory({ kind, selected, onSelect, describe }: { kind: string; selected: string | null; onSelect: (id: string) => void; describe: (r: AgentRun) => string }) {
  const ws = useWorkspaceId();
  const q = useQuery({ queryKey: ["agent-runs", ws, kind], queryFn: () => api<Paged<AgentRun>>("/intelligence/runs", { query: { workspace_id: ws, kind, page_size: 30 } }), refetchInterval: 5000 });
  if (!q.data?.items.length) return <p className="text-sm text-muted-foreground">No previous runs.</p>;
  return (
    <ul className="space-y-1">
      {q.data.items.map((r) => (
        <li key={r.id}>
          <button type="button" onClick={() => onSelect(r.id)} className={cn("w-full rounded-md border px-2.5 py-2 text-left text-sm hover:bg-muted", selected === r.id && "border-primary/40 bg-accent/40")}>
            <span className="line-clamp-2">{describe(r)}</span>
            <span className="mt-1 flex items-center gap-2 text-xs text-muted-foreground"><StatusBadge status={r.status} /> {relative(r.created_at)}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

export function CitedOutput({ markdown, sources, emptyText }: { markdown: string; sources: SourceRef[]; emptyText?: string }) {
  const [cite, setCite] = useState<CitationLike | null>(null);
  const open = (n: number) => { const s = sources.find((x) => x.marker === n); if (s) setCite(s as CitationLike); };
  if (!markdown) return <EmptyState title={emptyText ?? "No output"} />;
  return (
    <div className="grid gap-4 xl:grid-cols-[1fr_18rem]">
      <div className="min-w-0 rounded-xl border bg-card p-5"><Markdown content={markdown} onCite={open} citations={sources.map((s) => ({ marker: s.marker }))} /></div>
      <aside><SourceList sources={sources as CitationLike[]} onOpen={setCite} /></aside>
      <CitationSheet citation={cite} onClose={() => setCite(null)} />
    </div>
  );
}
