"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FlaskConical, GitCompareArrows, Loader2, Plus } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { EmptyState, ErrorState, Field, LoadingRows, PageHeader, StatusBadge, useKnowledgeBases } from "@/components/common";
import { fmtMetric } from "@/components/metrics";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { useAuth, useWorkspaceId } from "@/lib/auth";
import { errorMessage, relative } from "@/lib/format";
import type { EvalDataset, EvalRun } from "@/types/api";

export default function EvaluationPage() {
  const ws = useWorkspaceId();
  const router = useRouter();
  const qc = useQueryClient();
  const { canWrite } = useAuth();
  const kbs = useKnowledgeBases();
  const ds = useQuery({ queryKey: ["datasets", ws], queryFn: () => api<EvalDataset[]>("/evaluations/datasets", { query: { workspace_id: ws } }) });
  const runs = useQuery({ queryKey: ["eval-runs", ws], queryFn: () => api<{ items: EvalRun[] }>("/evaluations/runs", { query: { workspace_id: ws, page_size: 50 } }), refetchInterval: (s) => (s.state.data?.items.some((r) => ["queued", "running"].includes(r.status)) ? 2000 : false) });
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const [kb, setKb] = useState<string>();
  const [selected, setSelected] = useState<string[]>([]);
  const create = useMutation({
    mutationFn: () => api<EvalDataset>("/evaluations/datasets", { json: { workspace_id: ws, knowledge_base_id: kb, name, description: desc } }),
    onSuccess: (d) => { qc.invalidateQueries({ queryKey: ["datasets"] }); setOpen(false); router.push(`/evaluation/datasets/${d.id}`); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const dsName = Object.fromEntries((ds.data ?? []).map((d) => [d.id, d.name]));
  return (
    <div>
      <PageHeader title="Evaluation lab" description="Measure retrieval and answer quality against question sets with expected sources and facts. Metrics are deterministic; an LLM judge is optional and reported separately."
        actions={canWrite && <Button onClick={() => setOpen(true)}><Plus className="size-4" /> New dataset</Button>} />
      <div className="space-y-6">
        <Card>
          <CardHeader><CardTitle className="text-base">Datasets</CardTitle></CardHeader>
          <CardContent>
            {ds.isError ? <ErrorState error={ds.error} /> : ds.isPending ? <LoadingRows rows={2} /> : ds.data.length === 0 ? (
              <EmptyState icon={<FlaskConical className="size-8" />} title="No datasets yet" description="Create a dataset of questions, or load the demo data (it includes a 10-question dataset)." />
            ) : (
              <ul className="divide-y">
                {ds.data.map((d) => (
                  <li key={d.id}><Link href={`/evaluation/datasets/${d.id}`} className="flex flex-wrap items-center justify-between gap-2 py-2.5 hover:underline">
                    <span className="font-medium">{d.name}</span>
                    <span className="text-sm text-muted-foreground">{d.question_count} questions · {kbs.data?.find((k) => k.id === d.knowledge_base_id)?.name} · {relative(d.updated_at)}</span>
                  </Link></li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="flex-row items-center justify-between">
            <CardTitle className="text-base">Evaluation runs</CardTitle>
            <Button size="sm" variant="outline" disabled={selected.length < 2} onClick={() => router.push(`/evaluation/compare?runs=${selected.join(",")}`)}><GitCompareArrows className="size-4" /> Compare {selected.length || ""}</Button>
          </CardHeader>
          <CardContent className="overflow-x-auto">
            {runs.isPending ? <LoadingRows rows={3} /> : !runs.data?.items.length ? <p className="text-sm text-muted-foreground">No runs yet. Open a dataset and run an evaluation.</p> : (
              <Table>
                <TableHeader><TableRow><TableHead className="w-8"><span className="sr-only">Select</span></TableHead><TableHead>Run</TableHead><TableHead>Status</TableHead><TableHead className="text-right">Hit@5</TableHead><TableHead className="text-right">MRR</TableHead><TableHead className="text-right">Faithfulness</TableHead><TableHead className="text-right">Fact recall</TableHead><TableHead className="text-right">Composite</TableHead><TableHead>Model</TableHead></TableRow></TableHeader>
                <TableBody>
                  {runs.data.items.map((r) => (
                    <TableRow key={r.id}>
                      <TableCell><Checkbox aria-label={`Select ${r.name}`} checked={selected.includes(r.id)} onCheckedChange={(v) => setSelected(v ? [...selected, r.id] : selected.filter((x) => x !== r.id))} /></TableCell>
                      <TableCell><Link href={`/evaluation/runs/${r.id}`} className="font-medium hover:underline">{r.name}</Link><span className="block text-xs text-muted-foreground">{dsName[r.dataset_id]} · {relative(r.created_at)}</span></TableCell>
                      <TableCell><StatusBadge status={r.status} progress={r.progress} /></TableCell>
                      {["hit@5", "mrr", "faithfulness", "fact_recall", "composite"].map((k) => <TableCell key={k} className="text-right tabular-nums">{fmtMetric(k, r.metrics[k])}</TableCell>)}
                      <TableCell className="max-w-40 truncate text-xs text-muted-foreground">{r.config.answer_model}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </CardContent>
        </Card>
      </div>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader><DialogTitle>New evaluation dataset</DialogTitle></DialogHeader>
          <div className="space-y-3">
            <Field label="Name" htmlFor="dn"><Input id="dn" value={name} onChange={(e) => setName(e.target.value)} maxLength={160} /></Field>
            <Field label="Knowledge base" htmlFor="dkb"><Select value={kb} onValueChange={setKb}><SelectTrigger id="dkb" className="w-full"><SelectValue placeholder="Choose…" /></SelectTrigger><SelectContent>{kbs.data?.map((k) => <SelectItem key={k.id} value={k.id}>{k.name}</SelectItem>)}</SelectContent></Select></Field>
            <Field label="Description" htmlFor="dd"><Textarea id="dd" rows={2} value={desc} onChange={(e) => setDesc(e.target.value)} /></Field>
          </div>
          <DialogFooter><Button disabled={!name.trim() || !kb || create.isPending} onClick={() => create.mutate()}>{create.isPending && <Loader2 className="size-4 animate-spin" />} Create</Button></DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
