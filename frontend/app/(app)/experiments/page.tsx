"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Loader2, Microscope, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { ConfirmAction, EmptyState, Field, LoadingRows, MultiPicker, PageHeader, StatusBadge } from "@/components/common";
import { DEFAULT_GENERATION, DEFAULT_RETRIEVAL, GenerationConfigForm, RetrievalConfigForm } from "@/components/config-forms";
import { fmtMetric } from "@/components/metrics";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api } from "@/lib/api";
import { useAuth, useWorkspaceId } from "@/lib/auth";
import { errorMessage, relative } from "@/lib/format";
import type { EvalDataset, Experiment, ExperimentConfig, GenerationConfig, RetrievalConfig } from "@/types/api";

function summary(c: ExperimentConfig["config"]) {
  const r = c.retrieval;
  return `${r.method} · top ${r.top_k}${r.rerank ? " · rerank" : ""}${r.use_mmr ? ` · MMR λ${r.mmr_lambda}` : ""}${r.query_rewrite ? " · rewrite" : ""} · ${c.generation.provider}${c.generation.model ? `:${c.generation.model}` : ""} t=${c.generation.temperature}`;
}

export default function ExperimentsPage() {
  const ws = useWorkspaceId();
  const router = useRouter();
  const qc = useQueryClient();
  const { canWrite } = useAuth();
  const configs = useQuery({ queryKey: ["exp-configs", ws], queryFn: () => api<ExperimentConfig[]>("/experiments/configs", { query: { workspace_id: ws } }) });
  const exps = useQuery({ queryKey: ["experiments", ws], queryFn: () => api<Experiment[]>("/experiments", { query: { workspace_id: ws } }), refetchInterval: (s) => (s.state.data?.some((e) => e.status === "running") ? 3000 : false) });
  const datasets = useQuery({ queryKey: ["datasets", ws], queryFn: () => api<EvalDataset[]>("/evaluations/datasets", { query: { workspace_id: ws } }) });
  const [builder, setBuilder] = useState(false);
  const [name, setName] = useState("");
  const [retrieval, setRetrieval] = useState<RetrievalConfig>(DEFAULT_RETRIEVAL);
  const [generation, setGeneration] = useState<GenerationConfig>(DEFAULT_GENERATION);
  const [judge, setJudge] = useState(false);
  const [expOpen, setExpOpen] = useState(false);
  const [expName, setExpName] = useState("");
  const [dsId, setDsId] = useState<string>();
  const [cfgIds, setCfgIds] = useState<string[]>([]);

  const saveCfg = useMutation({
    mutationFn: () => api("/experiments/configs", { json: { workspace_id: ws, name, retrieval, generation, use_llm_judge: judge } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["exp-configs"] }); setBuilder(false); toast.success("Configuration saved"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const createExp = useMutation({
    mutationFn: () => api<Experiment>("/experiments", { json: { dataset_id: dsId, name: expName, config_ids: cfgIds } }),
    onSuccess: (e) => { qc.invalidateQueries({ queryKey: ["experiments"] }); router.push(`/experiments/${e.id}`); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const openBuilder = (from?: ExperimentConfig) => {
    setName(from ? `${from.name} (copy)` : "");
    setRetrieval(from?.config.retrieval ?? DEFAULT_RETRIEVAL);
    setGeneration(from?.config.generation ?? DEFAULT_GENERATION);
    setJudge(from?.config.use_llm_judge ?? false);
    setBuilder(true);
  };

  return (
    <div>
      <PageHeader title="RAG experimentation lab" description="Save retrieval/generation configurations, run them against an evaluation dataset, and compare metrics side by side. Every run stores its full configuration for reproducibility."
        actions={canWrite && <><Button variant="outline" onClick={() => openBuilder()}><Plus className="size-4" /> Configuration</Button><Button onClick={() => setExpOpen(true)} disabled={!configs.data?.length || !datasets.data?.length}><Microscope className="size-4" /> New experiment</Button></>} />
      <Tabs defaultValue="experiments">
        <TabsList><TabsTrigger value="experiments">Experiments</TabsTrigger><TabsTrigger value="configs">Configurations ({configs.data?.length ?? 0})</TabsTrigger></TabsList>
        <TabsContent value="experiments" className="mt-4">
          {exps.isPending ? <LoadingRows /> : !exps.data?.length ? <EmptyState icon={<Microscope className="size-8" />} title="No experiments yet" description="Create two or more configurations, then compare them on a dataset. The demo data includes three preset configurations." /> : (
            <div className="grid gap-3 md:grid-cols-2">
              {exps.data.map((e) => {
                const best = e.runs.find((r) => r.id === e.best_run_id);
                return (
                  <Link key={e.id} href={`/experiments/${e.id}`} className="rounded-xl border bg-card p-4 hover:border-primary/30">
                    <div className="flex items-start justify-between gap-2"><h2 className="font-medium">{e.name}</h2><StatusBadge status={e.status} /></div>
                    <p className="mt-1 text-sm text-muted-foreground">{e.runs.length} configurations · {relative(e.created_at)}</p>
                    {best && <p className="mt-2 text-sm">Best: <strong>{best.name}</strong> <Badge variant="secondary">composite {fmtMetric("composite", best.metrics.composite)}</Badge></p>}
                  </Link>
                );
              })}
            </div>
          )}
        </TabsContent>
        <TabsContent value="configs" className="mt-4">
          {configs.isPending ? <LoadingRows /> : !configs.data?.length ? <EmptyState title="No saved configurations" action={canWrite && <Button onClick={() => openBuilder()}><Plus className="size-4" /> Create one</Button>} /> : (
            <div className="space-y-2">
              {configs.data.map((c) => (
                <Card key={c.id}><CardContent className="flex flex-wrap items-center justify-between gap-2 py-3">
                  <div className="min-w-0"><p className="font-medium">{c.name}</p><p className="truncate text-xs text-muted-foreground">{summary(c.config)}</p></div>
                  {canWrite && <div className="flex gap-1">
                    <Button variant="ghost" size="sm" onClick={() => openBuilder(c)}><Copy className="size-3.5" /> Duplicate</Button>
                    <ConfirmAction trigger={<Button variant="ghost" size="icon-sm" aria-label="Delete configuration"><Trash2 className="size-3.5" /></Button>} title={`Delete “${c.name}”?`} description="Past runs keep their configuration snapshot."
                      onConfirm={async () => { await api(`/experiments/configs/${c.id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["exp-configs"] }); }} />
                  </div>}
                </CardContent></Card>
              ))}
            </div>
          )}
        </TabsContent>
      </Tabs>

      <Dialog open={builder} onOpenChange={setBuilder}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader><DialogTitle>Configuration builder</DialogTitle><DialogDescription>Chunking and embedding model are properties of the knowledge base (changing them requires re-indexing); they are captured in each run&apos;s snapshot.</DialogDescription></DialogHeader>
          <Field label="Name" htmlFor="cn"><Input id="cn" value={name} onChange={(e) => setName(e.target.value)} maxLength={160} placeholder="e.g. Hybrid, top 8, no MMR" /></Field>
          <div className="grid gap-6 md:grid-cols-2">
            <div><p className="mb-1 text-sm font-medium">Retrieval</p><RetrievalConfigForm value={retrieval} onChange={setRetrieval} advancedOpen /></div>
            <div><p className="mb-1 text-sm font-medium">Generation</p><GenerationConfigForm value={generation} onChange={setGeneration} />
              <label className="mt-2 flex items-center justify-between text-sm">LLM judge during evaluation <Switch checked={judge} onCheckedChange={setJudge} aria-label="LLM judge" /></label></div>
          </div>
          <DialogFooter><Button disabled={!name.trim() || saveCfg.isPending} onClick={() => saveCfg.mutate()}>{saveCfg.isPending && <Loader2 className="size-4 animate-spin" />} Save configuration</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={expOpen} onOpenChange={setExpOpen}>
        <DialogContent>
          <DialogHeader><DialogTitle>New experiment</DialogTitle><DialogDescription>Each selected configuration runs the whole dataset.</DialogDescription></DialogHeader>
          <div className="space-y-3">
            <Field label="Name" htmlFor="en"><Input id="en" value={expName} onChange={(e) => setExpName(e.target.value)} /></Field>
            <Field label="Dataset" htmlFor="eds"><Select value={dsId} onValueChange={setDsId}><SelectTrigger id="eds" className="w-full"><SelectValue placeholder="Choose…" /></SelectTrigger><SelectContent>{datasets.data?.map((d) => <SelectItem key={d.id} value={d.id}>{d.name} ({d.question_count})</SelectItem>)}</SelectContent></Select></Field>
            <Field label="Configurations"><MultiPicker label="Configurations" items={configs.data ?? []} selected={cfgIds} onChange={setCfgIds} max={8} emptyText="No configurations" render={(c) => <span className="block truncate">{c.name}</span>} /></Field>
          </div>
          <DialogFooter><Button disabled={!expName.trim() || !dsId || !cfgIds.length || createExp.isPending} onClick={() => createExp.mutate()}>{createExp.isPending && <Loader2 className="size-4 animate-spin" />} Run experiment</Button></DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
