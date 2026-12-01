"use client";

import { useMutation } from "@tanstack/react-query";
import { CalendarClock, FileText, ListChecks, Loader2, MessagesSquare, Plus, ScanSearch, Sparkles, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { toast } from "sonner";

import { AgentSteps, CitedOutput, RunControls, RunHistory, useRun, useStartRun } from "@/components/agents";
import { EmptyState, LoadingRows, MultiPicker, PageHeader, ScopePicker, useAllDocuments } from "@/components/common";
import { CitationSheet, type CitationLike } from "@/components/markdown";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api } from "@/lib/api";
import { useAuth, useWorkspaceId } from "@/lib/auth";
import { errorMessage } from "@/lib/format";
import type { AgentRun, Conversation, SourceRef } from "@/types/api";

function RunPane({ kind, runId, setRunId, render, describe }: { kind: string; runId: string | null; setRunId: (id: string | null) => void; render: (r: AgentRun) => React.ReactNode; describe: (r: AgentRun) => string }) {
  const run = useRun(runId);
  return (
    <div className="grid gap-6 lg:grid-cols-[1fr_16rem]">
      <div className="min-w-0 space-y-4">
        {!run.data ? <EmptyState title="Run a workflow to see results here" /> : (
          <>
            <Card>
              <CardHeader className="flex-row items-start justify-between"><CardTitle className="text-sm font-medium">Workflow</CardTitle><RunControls run={run.data} onDeleted={() => setRunId(null)} /></CardHeader>
              <CardContent><AgentSteps run={run.data} /></CardContent>
            </Card>
            {run.data.status === "completed" && run.data.output && render(run.data)}
          </>
        )}
      </div>
      <div><p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">History</p><RunHistory kind={kind} selected={runId} onSelect={setRunId} describe={describe} /></div>
    </div>
  );
}

const SUMMARY_TYPES = [["tldr", "TL;DR"], ["executive", "Executive summary"], ["detailed", "Detailed summary"], ["key_points", "Key points"], ["action_items", "Action items"], ["section", "Section summary"]];

function SummaryTab() {
  const { canWrite } = useAuth();
  const [kbIds, setKbIds] = useState<string[]>([]);
  const [docIds, setDocIds] = useState<string[]>([]);
  const [type, setType] = useState("executive");
  const [focus, setFocus] = useState("");
  const [runId, setRunId] = useState<string | null>(null);
  const start = useStartRun((r) => setRunId(r.id));
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 rounded-xl border bg-card p-3">
        <ScopePicker kbIds={kbIds} docIds={docIds} onKbIds={setKbIds} onDocIds={setDocIds} />
        <Select value={type} onValueChange={setType}><SelectTrigger size="sm" className="w-44" aria-label="Summary type"><SelectValue /></SelectTrigger>
          <SelectContent>{SUMMARY_TYPES.map(([v, l]) => <SelectItem key={v} value={v}>{l}</SelectItem>)}</SelectContent></Select>
        {type === "section" && <Input aria-label="Section" className="h-7 w-48" placeholder="Section name contains…" value={focus} onChange={(e) => setFocus(e.target.value)} />}
        <Button size="sm" disabled={!canWrite || start.isPending || (type === "section" && !focus)} onClick={() => start.mutate({ kind: "summary", summary_type: type, focus: focus || null, knowledge_base_ids: kbIds, document_ids: docIds })}>
          {start.isPending ? <Loader2 className="size-4 animate-spin" /> : <FileText className="size-4" />} Summarize
        </Button>
        <span className="text-xs text-muted-foreground">Multi-document when several documents are selected. Map-reduce with an LLM; centroid extractive otherwise.</span>
      </div>
      <RunPane kind="summary" runId={runId} setRunId={setRunId} describe={(r) => `${r.input?.params?.summary_type ?? "summary"} · ${(r.input?.document_ids ?? []).length || "all"} doc(s)`}
        render={(r) => <><Badge variant="secondary">{r.output!.mode} · {r.output!.chunks_considered} chunks considered</Badge><CitedOutput markdown={r.output!.summary_markdown} sources={r.output!.sources} /></>} />
    </div>
  );
}

type FieldSpec = { name: string; type: string; description: string };

function ExtractTab() {
  const { canWrite } = useAuth();
  const [docIds, setDocIds] = useState<string[]>([]);
  const [kbIds, setKbIds] = useState<string[]>([]);
  const [template, setTemplate] = useState("contract");
  const [fields, setFields] = useState<FieldSpec[]>([{ name: "", type: "string", description: "" }]);
  const [runId, setRunId] = useState<string | null>(null);
  const [cite, setCite] = useState<CitationLike | null>(null);
  const start = useStartRun((r) => setRunId(r.id));
  const valid = template !== "custom" || fields.every((f) => /^[a-z][a-z0-9_]{0,48}$/.test(f.name));
  return (
    <div className="space-y-4">
      <div className="space-y-3 rounded-xl border bg-card p-3">
        <div className="flex flex-wrap items-center gap-2">
          <ScopePicker kbIds={kbIds} docIds={docIds} onKbIds={setKbIds} onDocIds={setDocIds} />
          <Select value={template} onValueChange={setTemplate}><SelectTrigger size="sm" className="w-40" aria-label="Schema"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="contract">Contract terms</SelectItem><SelectItem value="report">Report metrics</SelectItem><SelectItem value="meeting">Meeting notes</SelectItem><SelectItem value="custom">Custom schema</SelectItem></SelectContent></Select>
          <Button size="sm" disabled={!canWrite || !valid || start.isPending} onClick={() => start.mutate({ kind: "extraction", knowledge_base_ids: kbIds, document_ids: docIds, ...(template === "custom" ? { schema_template: "custom", fields } : { schema_template: template }) })}>
            {start.isPending ? <Loader2 className="size-4 animate-spin" /> : <ListChecks className="size-4" />} Extract
          </Button>
        </div>
        {template === "custom" && (
          <div className="space-y-2">
            {fields.map((f, i) => (
              <div key={i} className="flex flex-wrap gap-2">
                <Input aria-label="Field name" className="h-8 w-40" placeholder="field_name" value={f.name} onChange={(e) => setFields(fields.map((x, j) => (j === i ? { ...x, name: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_") } : x)))} />
                <Select value={f.type} onValueChange={(v) => setFields(fields.map((x, j) => (j === i ? { ...x, type: v } : x)))}><SelectTrigger size="sm" className="w-28" aria-label="Field type"><SelectValue /></SelectTrigger>
                  <SelectContent>{["string", "number", "date", "list", "boolean"].map((t) => <SelectItem key={t} value={t}>{t}</SelectItem>)}</SelectContent></Select>
                <Input aria-label="Field description" className="h-8 min-w-48 flex-1" placeholder="What to extract" value={f.description} onChange={(e) => setFields(fields.map((x, j) => (j === i ? { ...x, description: e.target.value } : x)))} />
                <Button variant="ghost" size="icon-sm" aria-label="Remove field" disabled={fields.length === 1} onClick={() => setFields(fields.filter((_, j) => j !== i))}><Trash2 className="size-4" /></Button>
              </div>
            ))}
            <Button variant="outline" size="sm" disabled={fields.length >= 25} onClick={() => setFields([...fields, { name: "", type: "string", description: "" }])}><Plus className="size-4" /> Add field</Button>
          </div>
        )}
      </div>
      <RunPane kind="extraction" runId={runId} setRunId={setRunId} describe={(r) => `${r.input?.params?.schema_name ?? "extraction"} · ${(r.input?.document_ids ?? []).length || "all"} doc(s)`}
        render={(r) => {
          const o = r.output!;
          const sources: SourceRef[] = o.sources;
          return (
            <Card>
              <CardHeader className="flex-row flex-wrap items-center gap-2">
                <CardTitle className="text-base">Extracted fields</CardTitle>
                <Badge variant="secondary">{o.mode === "llm" ? "LLM + Pydantic validation" : "heuristic (no LLM)"}</Badge>
                {o.attempts > 1 && <Badge variant="outline">{o.attempts - 1} repair attempt(s)</Badge>}
                {o.missing_fields.length > 0 && <Badge variant="outline">{o.missing_fields.length} missing</Badge>}
              </CardHeader>
              <CardContent className="overflow-x-auto">
                <Table>
                  <TableHeader><TableRow><TableHead>Field</TableHead><TableHead>Value</TableHead><TableHead>Evidence</TableHead><TableHead>Status</TableHead></TableRow></TableHeader>
                  <TableBody>
                    {o.fields.map((f: FieldSpec) => {
                      const v = o.result[f.name];
                      return (
                        <TableRow key={f.name} className="align-top">
                          <TableCell className="font-medium">{f.name}<span className="block text-xs font-normal text-muted-foreground">{f.type}</span></TableCell>
                          <TableCell className="max-w-md whitespace-pre-wrap">{v.value == null ? <span className="text-muted-foreground">not stated</span> : Array.isArray(v.value) ? v.value.join("; ") : String(v.value)}</TableCell>
                          <TableCell>{v.sources.map((m: number) => <button key={m} type="button" className="mr-1 rounded border border-primary/30 bg-primary/8 px-1 text-xs font-semibold text-primary" onClick={() => setCite(sources.find((s) => s.marker === m) as CitationLike)}>S{m}</button>)}</TableCell>
                          <TableCell>{v.missing ? <Badge variant="outline">missing</Badge> : v.supported ? <Badge variant="outline" className="border-success/30 text-success">supported</Badge> : <Badge variant="outline" className="border-warning/40">unverified</Badge>}</TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
                {o.validation_errors.length > 0 && <p className="mt-2 text-xs text-destructive">Schema issues: {o.validation_errors.join("; ")}</p>}
                <details className="mt-3 text-sm"><summary className="cursor-pointer text-muted-foreground">JSON output</summary><pre className="mt-2 overflow-x-auto rounded-md bg-muted p-3 text-xs">{JSON.stringify(o.data, null, 2)}</pre></details>
              </CardContent>
              <CitationSheet citation={cite} onClose={() => setCite(null)} />
            </Card>
          );
        }} />
    </div>
  );
}

function TimelineTab() {
  const { canWrite } = useAuth();
  const [kbIds, setKbIds] = useState<string[]>([]);
  const [docIds, setDocIds] = useState<string[]>([]);
  const [runId, setRunId] = useState<string | null>(null);
  const [cite, setCite] = useState<CitationLike | null>(null);
  const start = useStartRun((r) => setRunId(r.id));
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 rounded-xl border bg-card p-3">
        <ScopePicker kbIds={kbIds} docIds={docIds} onKbIds={setKbIds} onDocIds={setDocIds} />
        <Button size="sm" disabled={!canWrite || start.isPending} onClick={() => start.mutate({ kind: "timeline", knowledge_base_ids: kbIds, document_ids: docIds })}>
          {start.isPending ? <Loader2 className="size-4 animate-spin" /> : <CalendarClock className="size-4" />} Build timeline
        </Button>
      </div>
      <RunPane kind="timeline" runId={runId} setRunId={setRunId} describe={(r) => `Timeline · ${(r.input?.document_ids ?? []).length || "all"} doc(s)`}
        render={(r) => {
          const events = r.output!.events as { date: string; date_text: string; precision: string; event: string; headline?: string; people: string[]; organizations: string[]; source: number; document_title: string }[];
          if (!events.length) return <EmptyState title="No dated events found" />;
          return (
            <Card>
              <CardContent className="pt-6">
                <ol className="relative space-y-4 border-l pl-5">
                  {events.map((e, i) => (
                    <li key={i}>
                      <span className="absolute -left-1.5 mt-1.5 size-3 rounded-full border-2 border-background bg-primary" />
                      <p className="text-xs font-semibold text-primary">{e.date_text} <span className="font-normal text-muted-foreground">· {e.precision}</span></p>
                      {e.headline && <p className="text-sm font-medium">{e.headline}</p>}
                      <p className="text-sm text-foreground/85">{e.event}
                        <button type="button" className="ml-1 rounded border border-primary/30 bg-primary/8 px-1 text-xs font-semibold text-primary" onClick={() => setCite(r.output!.sources.find((s: SourceRef) => s.marker === e.source))}>S{e.source}</button>
                      </p>
                      <p className="text-xs text-muted-foreground">{e.document_title}{[...e.people, ...e.organizations].length ? ` · ${[...e.people, ...e.organizations].join(", ")}` : ""}</p>
                    </li>
                  ))}
                </ol>
              </CardContent>
              <CitationSheet citation={cite} onClose={() => setCite(null)} />
            </Card>
          );
        }} />
    </div>
  );
}

function AnalysisTab({ initialDoc }: { initialDoc: string | null }) {
  const { canWrite } = useAuth();
  const ws = useWorkspaceId();
  const router = useRouter();
  const docs = useAllDocuments();
  const [doc, setDoc] = useState<string[]>(initialDoc ? [initialDoc] : []);
  const [runId, setRunId] = useState<string | null>(null);
  const start = useStartRun((r) => setRunId(r.id));
  const ask = useMutation({
    mutationFn: (q: string) => api<Conversation>("/chat/conversations", { json: { workspace_id: ws, document_ids: doc } }).then((c) => { sessionStorage.setItem(`documind.pending.${c.id}`, q); return c; }),
    onSuccess: (c) => router.push(`/chat/${c.id}`),
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 rounded-xl border bg-card p-3">
        <MultiPicker label="Document" items={docs.data ?? []} selected={doc} onChange={(v) => setDoc(v.slice(-1))} max={1} emptyText="No documents"
          render={(d) => <span className="block truncate">{d.title}</span>} />
        <Button size="sm" disabled={!canWrite || doc.length !== 1 || start.isPending} onClick={() => start.mutate({ kind: "analysis", document_ids: doc })}>
          {start.isPending ? <Loader2 className="size-4 animate-spin" /> : <ScanSearch className="size-4" />} Analyze document
        </Button>
      </div>
      <RunPane kind="analysis" runId={runId} setRunId={setRunId} describe={(r) => r.output?.document?.title ?? "Document analysis"}
        render={(r) => {
          const o = r.output!;
          const ents = o.structure.entities as Record<string, string[]>;
          return (
            <div className="space-y-4">
              <div className="grid gap-4 md:grid-cols-2">
                <Card>
                  <CardHeader><CardTitle className="text-base">{o.document.title}</CardTitle></CardHeader>
                  <CardContent className="space-y-2 text-sm">
                    <p>Type: <Badge>{o.document_type.type}</Badge> <span className="text-xs text-muted-foreground">({o.document_type.method})</span></p>
                    {o.document_type.rationale && <p className="text-muted-foreground">{o.document_type.rationale}</p>}
                    <p className="text-muted-foreground">{o.document.file_type.toUpperCase()} · {o.document.pages || "—"} pages · {o.document.chunks} chunks · ~{o.structure.tokens} tokens · {o.structure.tables} tables · {o.document.language ?? "language n/a"}</p>
                    <div className="flex flex-wrap gap-1">{o.structure.keywords.map((k: string) => <Badge key={k} variant="secondary">{k}</Badge>)}</div>
                  </CardContent>
                </Card>
                <Card>
                  <CardHeader><CardTitle className="text-base">Key entities</CardTitle></CardHeader>
                  <CardContent className="space-y-1.5 text-sm">
                    {Object.entries(ents).filter(([, v]) => v.length).map(([k, v]) => <p key={k}><span className="capitalize text-muted-foreground">{k}: </span>{v.slice(0, 10).join(", ")}</p>)}
                  </CardContent>
                </Card>
              </div>
              <Card>
                <CardHeader><CardTitle className="text-base">Outline</CardTitle></CardHeader>
                <CardContent><ol className="space-y-0.5 text-sm">{o.structure.outline.map((s: { section: string; page: number | null; chunk_id: string }) => (
                  <li key={s.chunk_id}><Link className="hover:underline" href={`/documents/${r.input.document_ids[0]}?chunk=${s.chunk_id}${s.page ? `&page=${s.page}` : ""}`}>{s.section}</Link>{s.page ? <span className="text-xs text-muted-foreground"> · p. {s.page}</span> : null}</li>
                ))}</ol></CardContent>
              </Card>
              <CitedOutput markdown={o.summary_markdown} sources={o.sources} />
              <Card>
                <CardHeader><CardTitle className="text-base">Suggested questions</CardTitle></CardHeader>
                <CardContent className="flex flex-wrap gap-2">
                  {o.suggested_queries.map((q: string) => <Button key={q} variant="outline" size="sm" className="h-auto whitespace-normal py-1.5 text-left" disabled={ask.isPending} onClick={() => ask.mutate(q)}><MessagesSquare className="size-3.5" /> {q}</Button>)}
                </CardContent>
              </Card>
            </div>
          );
        }} />
    </div>
  );
}

function IntelligenceInner() {
  const sp = useSearchParams();
  const router = useRouter();
  const tab = sp.get("tab") ?? "summary";
  return (
    <div>
      <PageHeader title="Analyze & extract" description="Summaries, schema-validated extraction, timelines and document analysis — each a LangGraph workflow with a visible step trace and citations." />
      <Tabs value={tab} onValueChange={(v) => router.replace(`/intelligence?tab=${v}`)}>
        <TabsList className="mb-4 flex h-auto w-full flex-wrap justify-start">
          <TabsTrigger value="summary"><FileText className="size-4" /> Summaries</TabsTrigger>
          <TabsTrigger value="extraction"><ListChecks className="size-4" /> Extraction</TabsTrigger>
          <TabsTrigger value="timeline"><CalendarClock className="size-4" /> Timeline</TabsTrigger>
          <TabsTrigger value="analysis"><Sparkles className="size-4" /> Document analysis</TabsTrigger>
        </TabsList>
        <TabsContent value="summary"><SummaryTab /></TabsContent>
        <TabsContent value="extraction"><ExtractTab /></TabsContent>
        <TabsContent value="timeline"><TimelineTab /></TabsContent>
        <TabsContent value="analysis"><AnalysisTab initialDoc={sp.get("doc")} /></TabsContent>
      </Tabs>
    </div>
  );
}

export default function IntelligencePage() {
  return <Suspense fallback={<LoadingRows rows={6} />}><IntelligenceInner /></Suspense>;
}
