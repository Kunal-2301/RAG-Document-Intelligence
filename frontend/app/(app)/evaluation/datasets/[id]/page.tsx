"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Download, Loader2, Pencil, Play, Plus, Trash2, Upload } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { ConfirmAction, EmptyState, ErrorState, Field, LoadingRows, MultiPicker, PageHeader, useAllDocuments } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { api, apiFetch, download } from "@/lib/api";
import { useAuth, useWorkspaceId } from "@/lib/auth";
import { errorMessage } from "@/lib/format";
import type { EvalDataset, EvalQuestion, EvalRun, ExperimentConfig } from "@/types/api";

const EMPTY: Omit<EvalQuestion, "id"> = { question: "", expected_answer: "", expected_document_ids: [], expected_chunk_ids: [], expected_facts: [], difficulty: "medium", category: "general" };

export default function DatasetPage() {
  const { id } = useParams<{ id: string }>();
  const ws = useWorkspaceId();
  const router = useRouter();
  const qc = useQueryClient();
  const { canWrite } = useAuth();
  const ds = useQuery({ queryKey: ["dataset", id], queryFn: () => api<EvalDataset>(`/evaluations/datasets/${id}`) });
  const docs = useAllDocuments(ds.data ? [ds.data.knowledge_base_id] : undefined);
  const configs = useQuery({ queryKey: ["exp-configs", ws], queryFn: () => api<ExperimentConfig[]>("/experiments/configs", { query: { workspace_id: ws } }) });
  const [edit, setEdit] = useState<(Omit<EvalQuestion, "id"> & { id?: string }) | null>(null);
  const [facts, setFacts] = useState("");
  const [runOpen, setRunOpen] = useState(false);
  const [cfg, setCfg] = useState("default");
  const [judge, setJudge] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["dataset", id] });

  const saveQ = useMutation({
    mutationFn: () => {
      const body = { ...edit!, expected_facts: facts.split(/\n|;/).map((f) => f.trim()).filter(Boolean) };
      delete (body as { id?: string }).id;
      return edit!.id ? api(`/evaluations/datasets/${id}/questions/${edit!.id}`, { method: "PATCH", json: body }) : api(`/evaluations/datasets/${id}/questions`, { json: body });
    },
    onSuccess: () => { setEdit(null); refresh(); toast.success("Question saved"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const run = useMutation({
    mutationFn: () => api<EvalRun>("/evaluations/runs", { json: { dataset_id: id, config_id: cfg === "default" ? null : cfg, use_llm_judge: judge } }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["eval-runs"] }); router.push(`/evaluation/runs/${r.id}`); },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (ds.isError) return <ErrorState error={ds.error} onRetry={() => ds.refetch()} />;
  if (ds.isPending) return <LoadingRows rows={6} />;
  const d = ds.data;
  const docName = Object.fromEntries((docs.data ?? []).map((x) => [x.id, x.title]));
  return (
    <div>
      <Link href="/evaluation" className="mb-2 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="size-4" /> Evaluation lab</Link>
      <PageHeader title={d.name} description={d.description || `${d.question_count} questions`} actions={<>
        <Button variant="outline" size="sm" onClick={() => download(`/evaluations/datasets/${id}/export`)}><Download className="size-4" /> Export JSON</Button>
        {canWrite && <>
          <Button variant="outline" size="sm" onClick={() => file.current?.click()}><Upload className="size-4" /> Import</Button>
          <input ref={file} type="file" accept=".json,.csv" className="hidden" onChange={async (e) => {
            const f = e.target.files?.[0]; e.target.value = ""; if (!f) return;
            const form = new FormData(); form.append("file", f);
            try { const r = await (await apiFetch(`/evaluations/datasets/${id}/import`, { method: "POST", form })).json(); toast.success(`Imported ${r.imported} question(s)`); r.warnings.slice(0, 3).forEach((w: string) => toast.warning(w)); refresh(); }
            catch (err) { toast.error(errorMessage(err)); }
          }} />
          <Button variant="outline" size="sm" onClick={() => { setEdit({ ...EMPTY }); setFacts(""); }}><Plus className="size-4" /> Question</Button>
          <Button size="sm" disabled={!d.question_count} onClick={() => setRunOpen(true)}><Play className="size-4" /> Run evaluation</Button>
          <ConfirmAction trigger={<Button variant="ghost" size="icon-sm" aria-label="Delete dataset"><Trash2 className="size-4" /></Button>} title="Delete this dataset?" description="Its questions and all evaluation runs are deleted."
            onConfirm={async () => { await api(`/evaluations/datasets/${id}`, { method: "DELETE" }); router.replace("/evaluation"); }} />
        </>}
      </>} />
      {!d.questions?.length ? <EmptyState title="No questions yet" description="Add questions with expected source documents and key facts, or import a JSON/CSV file." /> : (
        <div className="overflow-x-auto rounded-xl border bg-card">
          <Table>
            <TableHeader><TableRow><TableHead>Question</TableHead><TableHead>Expected sources</TableHead><TableHead>Facts</TableHead><TableHead>Category</TableHead><TableHead className="w-20"><span className="sr-only">Actions</span></TableHead></TableRow></TableHeader>
            <TableBody>
              {d.questions.map((q) => (
                <TableRow key={q.id} className="align-top">
                  <TableCell className="max-w-md"><p className="font-medium">{q.question}</p>{q.expected_answer && <p className="text-xs text-muted-foreground">{q.expected_answer}</p>}</TableCell>
                  <TableCell className="max-w-56 text-xs">{q.expected_document_ids.map((x) => docName[x] ?? "unknown").join(", ") || "—"}</TableCell>
                  <TableCell className="text-xs">{q.expected_facts.join("; ") || "—"}</TableCell>
                  <TableCell><Badge variant="secondary">{q.category}</Badge> <Badge variant="outline">{q.difficulty}</Badge></TableCell>
                  <TableCell>{canWrite && <div className="flex">
                    <Button variant="ghost" size="icon-sm" aria-label="Edit question" onClick={() => { setEdit(q); setFacts(q.expected_facts.join("\n")); }}><Pencil className="size-3.5" /></Button>
                    <ConfirmAction trigger={<Button variant="ghost" size="icon-sm" aria-label="Delete question"><Trash2 className="size-3.5" /></Button>} title="Delete question?" description={q.question}
                      onConfirm={async () => { await api(`/evaluations/datasets/${id}/questions/${q.id}`, { method: "DELETE" }); refresh(); }} />
                  </div>}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}

      <Dialog open={!!edit} onOpenChange={(o) => !o && setEdit(null)}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
          <DialogHeader><DialogTitle>{edit?.id ? "Edit question" : "New question"}</DialogTitle><DialogDescription>Relevance is judged by expected documents (refined by facts) or explicit chunk ids.</DialogDescription></DialogHeader>
          {edit && <div className="space-y-3">
            <Field label="Question" htmlFor="q"><Textarea id="q" rows={2} value={edit.question} onChange={(e) => setEdit({ ...edit, question: e.target.value })} /></Field>
            <Field label="Expected answer" htmlFor="ea"><Textarea id="ea" rows={2} value={edit.expected_answer} onChange={(e) => setEdit({ ...edit, expected_answer: e.target.value })} /></Field>
            <Field label="Expected source documents">
              <MultiPicker label="Documents" items={docs.data ?? []} selected={edit.expected_document_ids} onChange={(v) => setEdit({ ...edit, expected_document_ids: v })} emptyText="No documents" render={(x) => <span className="block truncate">{x.title}</span>} />
            </Field>
            <Field label="Expected facts" htmlFor="ef" hint="One per line. Used for fact recall and to refine chunk relevance."><Textarea id="ef" rows={3} value={facts} onChange={(e) => setFacts(e.target.value)} /></Field>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Difficulty" htmlFor="dif"><Select value={edit.difficulty} onValueChange={(v) => setEdit({ ...edit, difficulty: v })}><SelectTrigger id="dif" className="w-full"><SelectValue /></SelectTrigger><SelectContent>{["easy", "medium", "hard"].map((x) => <SelectItem key={x} value={x}>{x}</SelectItem>)}</SelectContent></Select></Field>
              <Field label="Category" htmlFor="cat"><Input id="cat" value={edit.category} onChange={(e) => setEdit({ ...edit, category: e.target.value })} maxLength={60} /></Field>
            </div>
          </div>}
          <DialogFooter><Button disabled={!edit || edit.question.trim().length < 3 || saveQ.isPending} onClick={() => saveQ.mutate()}>{saveQ.isPending && <Loader2 className="size-4 animate-spin" />} Save</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={runOpen} onOpenChange={setRunOpen}>
        <DialogContent>
          <DialogHeader><DialogTitle>Run evaluation</DialogTitle><DialogDescription>Every question goes through the full RAG pipeline. The exact configuration (retrieval, generation, chunking, embedding, reranker) is snapshotted for reproducibility.</DialogDescription></DialogHeader>
          <Field label="Configuration" htmlFor="cfg">
            <Select value={cfg} onValueChange={setCfg}><SelectTrigger id="cfg" className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent><SelectItem value="default">Knowledge base defaults</SelectItem>{configs.data?.map((c) => <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>)}</SelectContent></Select>
          </Field>
          <label className="flex items-center justify-between text-sm">Also run LLM judge (needs a provider) <Switch checked={judge} onCheckedChange={setJudge} aria-label="LLM judge" /></label>
          <DialogFooter><Button disabled={run.isPending} onClick={() => run.mutate()}>{run.isPending && <Loader2 className="size-4 animate-spin" />} Start</Button></DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
