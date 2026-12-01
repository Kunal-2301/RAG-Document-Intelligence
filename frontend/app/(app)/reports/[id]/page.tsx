"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Download, Loader2, Pencil, Plus, RefreshCcw, Save, Trash2, X } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { ConfirmAction, ErrorState, EvidenceBadge, LoadingRows, PageHeader, StatusBadge } from "@/components/common";
import { CitationSheet, Markdown, SourceList, type CitationLike } from "@/components/markdown";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Progress } from "@/components/ui/progress";
import { Textarea } from "@/components/ui/textarea";
import { api, download } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { errorMessage } from "@/lib/format";
import type { Report, ReportSection, SourceRef } from "@/types/api";

function SectionCard({ report, s, onCite, busy }: { report: Report; s: ReportSection; onCite: (n: number) => void; busy: boolean }) {
  const qc = useQueryClient();
  const { canWrite } = useAuth();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(s.content);
  const refresh = () => qc.invalidateQueries({ queryKey: ["report", report.id] });
  const save = useMutation({
    mutationFn: () => api(`/reports/${report.id}/sections/${s.id}`, { method: "PATCH", json: { content: text } }),
    onSuccess: () => { setEditing(false); refresh(); toast.success("Section saved"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const regen = useMutation({
    mutationFn: () => api(`/reports/${report.id}/sections/${s.id}/regenerate`, { method: "POST" }),
    onSuccess: refresh,
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <section className="rounded-xl border bg-card p-5">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h2 className="flex-1 text-lg font-semibold">{s.title}</h2>
        {s.instructions === "__summary__" && <Badge variant="secondary">synthesised from other sections</Badge>}
        {s.edited && <Badge variant="outline">edited</Badge>}
        <EvidenceBadge level={s.evidence_quality} />
        {s.status !== "completed" && <StatusBadge status={s.status} />}
        {canWrite && !editing && (
          <>
            <Button variant="ghost" size="sm" disabled={busy} onClick={() => { setText(s.content); setEditing(true); }}><Pencil className="size-3.5" /> Edit</Button>
            <Button variant="ghost" size="sm" disabled={busy || regen.isPending} onClick={() => regen.mutate()}><RefreshCcw className="size-3.5" /> Regenerate</Button>
            <ConfirmAction trigger={<Button variant="ghost" size="icon-sm" aria-label="Delete section"><Trash2 className="size-3.5" /></Button>} title="Delete this section?" description="The section is removed from the report."
              onConfirm={async () => { await api(`/reports/${report.id}/sections/${s.id}`, { method: "DELETE" }); refresh(); }} />
          </>
        )}
      </div>
      {editing ? (
        <div className="space-y-2">
          <Textarea aria-label="Section content (Markdown)" rows={12} value={text} onChange={(e) => setText(e.target.value)} className="font-mono text-sm" />
          <p className="text-xs text-muted-foreground">Markdown. Keep [S#] markers to preserve citations; removed markers drop their sources.</p>
          <div className="flex gap-2"><Button size="sm" onClick={() => save.mutate()} disabled={save.isPending}><Save className="size-4" /> Save</Button><Button size="sm" variant="ghost" onClick={() => setEditing(false)}><X className="size-4" /> Cancel</Button></div>
        </div>
      ) : s.content ? <Markdown content={s.content} onCite={onCite} citations={s.citations.map((c) => ({ marker: c.marker }))} /> : <p className="text-sm text-muted-foreground">{["queued", "running", "pending"].includes(s.status) ? "Generating…" : "Empty"}</p>}
    </section>
  );
}

export default function ReportPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const qc = useQueryClient();
  const { canWrite } = useAuth();
  const [cite, setCite] = useState<CitationLike | null>(null);
  const [newTitle, setNewTitle] = useState("");
  const q = useQuery({ queryKey: ["report", id], queryFn: () => api<Report>(`/reports/${id}`), refetchInterval: (s) => (s.state.data && ["queued", "running"].includes(s.state.data.status) ? 1500 : false) });
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (q.isPending) return <LoadingRows rows={8} />;
  const r = q.data;
  const busy = ["queued", "running"].includes(r.status);
  const sources = Object.values(Object.fromEntries((r.sections ?? []).flatMap((s) => s.citations).map((c) => [c.marker, c]))).sort((a, b) => a.marker - b.marker) as SourceRef[];
  const open = (n: number) => { const s = sources.find((x) => x.marker === n); if (s) setCite(s as CitationLike); };
  const exp = (format: string) => download(`/reports/${id}/export`, { format }).catch((e) => toast.error(errorMessage(e)));
  return (
    <div>
      <Link href="/reports" className="mb-2 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="size-4" /> Reports</Link>
      <PageHeader title={r.title} description={r.topic} actions={<>
        <StatusBadge status={r.status} progress={r.progress} />
        <DropdownMenu>
          <DropdownMenuTrigger asChild><Button variant="outline" size="sm" disabled={busy}><Download className="size-4" /> Export</Button></DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={() => exp("md")}>Markdown (.md)</DropdownMenuItem>
            <DropdownMenuItem onSelect={() => exp("pdf")}>PDF (.pdf)</DropdownMenuItem>
            <DropdownMenuItem onSelect={() => exp("docx")}>Word (.docx)</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
        {canWrite && <Button variant="outline" size="sm" disabled={busy} onClick={() => api(`/reports/${id}/regenerate`, { method: "POST" }).then(() => qc.invalidateQueries({ queryKey: ["report", id] })).catch((e) => toast.error(errorMessage(e)))}><RefreshCcw className="size-4" /> Regenerate all</Button>}
        {canWrite && <ConfirmAction trigger={<Button variant="ghost" size="icon-sm" aria-label="Delete report"><Trash2 className="size-4" /></Button>} title="Delete this report?" description="This cannot be undone."
          onConfirm={async () => { await api(`/reports/${id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["reports"] }); router.replace("/reports"); }} />}
      </>} />
      {busy && <div className="mb-4 space-y-1"><Progress value={r.progress * 100} /><p className="text-xs text-muted-foreground"><Loader2 className="mr-1 inline size-3 animate-spin" />Generating sections with evidence retrieval…</p></div>}
      {r.error && <p role="alert" className="mb-4 text-sm text-destructive">{r.error}</p>}
      <div className="grid gap-6 xl:grid-cols-[1fr_18rem]">
        <div className="min-w-0 space-y-4">
          {r.sections?.map((s) => <SectionCard key={`${s.id}-${s.updated_at}`} report={r} s={s} onCite={open} busy={busy} />)}
          {canWrite && (
            <form className="flex gap-2" onSubmit={async (e) => { e.preventDefault(); try { await api(`/reports/${id}/sections`, { json: { title: newTitle, instructions: "" } }); setNewTitle(""); qc.invalidateQueries({ queryKey: ["report", id] }); toast.success("Section added — regenerate it to fill it with evidence"); } catch (err) { toast.error(errorMessage(err)); } }}>
              <Input aria-label="New section title" placeholder="Add a section…" value={newTitle} onChange={(e) => setNewTitle(e.target.value)} />
              <Button type="submit" variant="outline" disabled={!newTitle.trim()}><Plus className="size-4" /> Add</Button>
            </form>
          )}
        </div>
        <aside className="xl:sticky xl:top-4 xl:self-start"><SourceList sources={sources as CitationLike[]} onOpen={setCite} empty={<p className="text-sm text-muted-foreground">Sources appear as sections are written.</p>} /></aside>
      </div>
      <CitationSheet citation={cite} onClose={() => setCite(null)} />
    </div>
  );
}
