"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Plus, ScrollText, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { EmptyState, ErrorState, Field, LoadingRows, PageHeader, ScopePicker, StatusBadge } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { useAuth, useWorkspaceId } from "@/lib/auth";
import { errorMessage, relative } from "@/lib/format";
import type { Report } from "@/types/api";

const TYPES: [string, string][] = [["research", "Research report"], ["executive_summary", "Executive summary"], ["document_analysis", "Document analysis"], ["comparison", "Comparison report"], ["compliance_checklist", "Compliance checklist"], ["meeting_brief", "Meeting brief"], ["technical", "Technical report"], ["custom", "Custom"]];

function NewReport({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const ws = useWorkspaceId();
  const router = useRouter();
  const qc = useQueryClient();
  const tpl = useQuery({ queryKey: ["report-templates"], queryFn: () => api<Record<string, { title: string; synthesised: boolean }[]>>("/reports/templates") });
  const [title, setTitle] = useState("");
  const [type, setType] = useState("research");
  const [topic, setTopic] = useState("");
  const [kbIds, setKbIds] = useState<string[]>([]);
  const [docIds, setDocIds] = useState<string[]>([]);
  const [sections, setSections] = useState<{ title: string; instructions: string }[]>([{ title: "", instructions: "" }]);
  const m = useMutation({
    mutationFn: () => api<Report>("/reports", { json: { workspace_id: ws, title, report_type: type, topic, knowledge_base_ids: kbIds, document_ids: docIds, sections: type === "custom" ? sections.filter((s) => s.title.trim()) : [] } }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["reports"] }); onOpenChange(false); router.push(`/reports/${r.id}`); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader><DialogTitle>New report</DialogTitle><DialogDescription>Each section retrieves its own evidence and is written with citations. Generation runs in the background.</DialogDescription></DialogHeader>
        <div className="space-y-3">
          <Field label="Title" htmlFor="rt"><Input id="rt" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={300} /></Field>
          <Field label="Report type" htmlFor="rtype">
            <Select value={type} onValueChange={setType}><SelectTrigger id="rtype" className="w-full"><SelectValue /></SelectTrigger><SelectContent>{TYPES.map(([v, l]) => <SelectItem key={v} value={v}>{l}</SelectItem>)}</SelectContent></Select>
          </Field>
          {type !== "custom" && tpl.data?.[type] && <p className="text-xs text-muted-foreground">Sections: {tpl.data[type].map((s) => s.title).join(" · ")}</p>}
          <Field label="Topic / brief" htmlFor="topic" hint="Guides retrieval for every section."><Textarea id="topic" rows={3} value={topic} onChange={(e) => setTopic(e.target.value)} maxLength={2000} /></Field>
          <ScopePicker kbIds={kbIds} docIds={docIds} onKbIds={setKbIds} onDocIds={setDocIds} />
          {type === "custom" && (
            <div className="space-y-2">
              <p className="text-sm font-medium">Sections</p>
              {sections.map((s, i) => (
                <div key={i} className="flex gap-2">
                  <Input aria-label="Section title" placeholder="Title" value={s.title} onChange={(e) => setSections(sections.map((x, j) => (j === i ? { ...x, title: e.target.value } : x)))} />
                  <Input aria-label="Section instructions" placeholder="What it should cover" value={s.instructions} onChange={(e) => setSections(sections.map((x, j) => (j === i ? { ...x, instructions: e.target.value } : x)))} />
                  <Button variant="ghost" size="icon" aria-label="Remove section" disabled={sections.length === 1} onClick={() => setSections(sections.filter((_, j) => j !== i))}><Trash2 className="size-4" /></Button>
                </div>
              ))}
              <Button variant="outline" size="sm" onClick={() => setSections([...sections, { title: "", instructions: "" }])}><Plus className="size-4" /> Add section</Button>
            </div>
          )}
        </div>
        <DialogFooter><Button disabled={!title.trim() || topic.trim().length < 3 || m.isPending} onClick={() => m.mutate()}>{m.isPending && <Loader2 className="size-4 animate-spin" />} Generate report</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export default function ReportsPage() {
  const ws = useWorkspaceId();
  const { canWrite } = useAuth();
  const [open, setOpen] = useState(false);
  const q = useQuery({ queryKey: ["reports", ws], queryFn: () => api<{ items: Report[]; total: number }>("/reports", { query: { workspace_id: ws } }), refetchInterval: (s) => (s.state.data?.items.some((r) => ["queued", "running"].includes(r.status)) ? 2000 : false) });
  return (
    <div>
      <PageHeader title="Reports" description="Evidence-based reports from your knowledge bases. Edit sections, regenerate any part, export to Markdown, PDF or DOCX." actions={canWrite && <Button onClick={() => setOpen(true)}><Plus className="size-4" /> New report</Button>} />
      {q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : q.isPending ? <LoadingRows /> : q.data.items.length === 0 ? (
        <EmptyState icon={<ScrollText className="size-8" />} title="No reports yet" description="Generate a research report, executive summary, compliance checklist or a custom report." action={canWrite && <Button onClick={() => setOpen(true)}><Plus className="size-4" /> New report</Button>} />
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {q.data.items.map((r) => (
            <Link key={r.id} href={`/reports/${r.id}`} className="rounded-xl border bg-card p-4 transition-colors hover:border-primary/30">
              <div className="flex items-start justify-between gap-2"><h2 className="font-medium">{r.title}</h2><StatusBadge status={r.status} progress={r.progress} /></div>
              <p className="mt-1 line-clamp-2 text-sm text-muted-foreground">{r.topic}</p>
              <p className="mt-2 text-xs capitalize text-muted-foreground">{r.report_type.replace(/_/g, " ")} · updated {relative(r.updated_at)}</p>
            </Link>
          ))}
        </div>
      )}
      <NewReport open={open} onOpenChange={setOpen} />
    </div>
  );
}
