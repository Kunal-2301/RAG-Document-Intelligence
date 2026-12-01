"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, FlaskConical, Loader2, MessagesSquare, RefreshCcw, Save, Upload } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { toast } from "sonner";

import { AnalyticsView } from "@/components/analytics-view";
import { ConfirmAction, EmptyState, ErrorState, Field, LoadingRows, PageHeader, StatCard, StatusBadge } from "@/components/common";
import { ChunkingConfigForm, RetrievalConfigForm } from "@/components/config-forms";
import { DocumentTable, UploadDialog } from "@/components/documents";
import { SearchPanel } from "@/components/search-panel";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { useDocumentEvents } from "@/hooks/use-live";
import { api } from "@/lib/api";
import { useAuth, useWorkspaceId } from "@/lib/auth";
import { bytes, errorMessage, relative } from "@/lib/format";
import type { ChunkingConfig, Conversation, EvalDataset, KnowledgeBase, Paged, RetrievalConfig } from "@/types/api";

const TABS = ["overview", "documents", "chat", "search", "analytics", "evaluation", "settings"] as const;

function KbChat({ kb }: { kb: KnowledgeBase }) {
  const ws = useWorkspaceId();
  const router = useRouter();
  const convs = useQuery({ queryKey: ["conversations", ws], queryFn: () => api<Paged<Conversation>>("/chat/conversations", { query: { workspace_id: ws, page_size: 100 } }) });
  const start = useMutation({
    mutationFn: () => api<Conversation>("/chat/conversations", { json: { workspace_id: ws, knowledge_base_ids: [kb.id] } }),
    onSuccess: (c) => router.push(`/chat/${c.id}`),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const mine = (convs.data?.items ?? []).filter((c) => c.knowledge_base_ids.includes(kb.id));
  return (
    <div className="space-y-3">
      <Button onClick={() => start.mutate()} disabled={start.isPending}><MessagesSquare className="size-4" /> New conversation with this knowledge base</Button>
      {convs.isPending ? <LoadingRows rows={3} /> : mine.length === 0 ? <EmptyState title="No conversations use this knowledge base yet" /> : (
        <ul className="divide-y rounded-xl border bg-card">
          {mine.map((c) => (
            <li key={c.id}><Link href={`/chat/${c.id}`} className="flex justify-between gap-3 px-4 py-2.5 text-sm hover:bg-muted/50"><span className="truncate font-medium">{c.title}</span><span className="shrink-0 text-muted-foreground">{c.message_count} msgs · {relative(c.updated_at)}</span></Link></li>
          ))}
        </ul>
      )}
    </div>
  );
}

function KbEvaluation({ kb }: { kb: KnowledgeBase }) {
  const ws = useWorkspaceId();
  const ds = useQuery({ queryKey: ["datasets", ws], queryFn: () => api<EvalDataset[]>("/evaluations/datasets", { query: { workspace_id: ws } }) });
  const mine = (ds.data ?? []).filter((d) => d.knowledge_base_id === kb.id);
  return (
    <div className="space-y-3">
      <Button asChild variant="outline"><Link href="/evaluation"><FlaskConical className="size-4" /> Open evaluation lab</Link></Button>
      {ds.isPending ? <LoadingRows rows={2} /> : mine.length === 0 ? <EmptyState title="No evaluation datasets for this knowledge base" description="Create a dataset of questions with expected sources to measure retrieval and answer quality." /> : (
        <ul className="divide-y rounded-xl border bg-card">
          {mine.map((d) => (
            <li key={d.id}><Link href={`/evaluation/datasets/${d.id}`} className="flex justify-between px-4 py-2.5 text-sm hover:bg-muted/50"><span className="font-medium">{d.name}</span><span className="text-muted-foreground">{d.question_count} questions</span></Link></li>
          ))}
        </ul>
      )}
    </div>
  );
}

function KbSettings({ kb }: { kb: KnowledgeBase }) {
  const qc = useQueryClient();
  const router = useRouter();
  const { canWrite, canManage } = useAuth();
  const [name, setName] = useState(kb.name);
  const [description, setDescription] = useState(kb.description);
  const [instructions, setInstructions] = useState(kb.instructions);
  const [chunking, setChunking] = useState<ChunkingConfig>(kb.chunking_config);
  const [retrieval, setRetrieval] = useState<RetrievalConfig>(kb.retrieval_config);
  const models = useQuery({ queryKey: ["emb-models"], queryFn: () => api<{ models: { provider: string; model: string; dim: number; description: string }[] }>("/knowledge-bases/embedding-models") });
  const [emb, setEmb] = useState(`${kb.embedding_provider}|${kb.embedding_model}`);
  const save = useMutation({
    mutationFn: () => api<KnowledgeBase>(`/knowledge-bases/${kb.id}`, { method: "PATCH", json: { name, description, instructions, chunking_config: chunking, retrieval_config: retrieval } }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["kb", kb.id] });
      qc.invalidateQueries({ queryKey: ["kbs"] });
      toast.success("Settings saved");
      if (r.notice) toast.info(r.notice, { action: { label: "Re-index now", onClick: () => api(`/knowledge-bases/${kb.id}/reindex`, { method: "POST" }).then(() => toast.success("Re-indexing started")) } });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const changeEmb = useMutation({
    mutationFn: () => { const [provider, model] = emb.split("|"); return api(`/knowledge-bases/${kb.id}/embedding-model`, { json: { provider, model } }); },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["kb", kb.id] }); toast.success("Embedding model changed; all documents are being re-embedded."); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const ro = !canWrite;
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card>
        <CardHeader><CardTitle className="text-base">General</CardTitle></CardHeader>
        <CardContent className="space-y-3">
          <Field label="Name" htmlFor="n"><Input id="n" value={name} disabled={ro} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Description" htmlFor="d"><Textarea id="d" value={description} disabled={ro} rows={2} onChange={(e) => setDescription(e.target.value)} /></Field>
          <Field label="Answering instructions" htmlFor="i" hint="Treated as admin instructions: below system safety rules, above user questions."><Textarea id="i" value={instructions} disabled={ro} rows={4} onChange={(e) => setInstructions(e.target.value)} /></Field>
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle className="text-base">Chunking</CardTitle><CardDescription>Applies to new uploads; re-index to apply to existing documents.</CardDescription></CardHeader>
        <CardContent><ChunkingConfigForm value={chunking} onChange={setChunking} /></CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle className="text-base">Retrieval</CardTitle><CardDescription>Defaults for chat, reports and agents using this knowledge base.</CardDescription></CardHeader>
        <CardContent><RetrievalConfigForm value={retrieval} onChange={setRetrieval} /></CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle className="text-base">Embedding model</CardTitle><CardDescription>Changing the model re-embeds every document. Vectors of different models/dimensions are never mixed.</CardDescription></CardHeader>
        <CardContent className="space-y-3">
          <Select value={emb} onValueChange={setEmb} disabled={!canManage}>
            <SelectTrigger className="w-full" aria-label="Embedding model"><SelectValue /></SelectTrigger>
            <SelectContent>
              {(models.data?.models ?? []).map((m) => <SelectItem key={`${m.provider}|${m.model}`} value={`${m.provider}|${m.model}`}>{m.model} ({m.dim}d · {m.provider})</SelectItem>)}
            </SelectContent>
          </Select>
          <p className="text-xs text-muted-foreground">{models.data?.models.find((m) => `${m.provider}|${m.model}` === emb)?.description}</p>
          <ConfirmAction
            trigger={<Button variant="outline" disabled={!canManage || emb === `${kb.embedding_provider}|${kb.embedding_model}`}>Switch model &amp; re-embed</Button>}
            title="Re-embed all documents?" confirmLabel="Re-embed" destructive={false}
            description="Existing vectors are dropped and every document is re-processed with the new model. Search quality may be reduced until it finishes."
            onConfirm={() => changeEmb.mutateAsync()}
          />
        </CardContent>
      </Card>
      <div className="flex flex-wrap gap-2 lg:col-span-2">
        <Button onClick={() => save.mutate()} disabled={ro || save.isPending}>{save.isPending ? <Loader2 className="size-4 animate-spin" /> : <Save className="size-4" />} Save settings</Button>
        {canManage && (
          <ConfirmAction
            trigger={<Button variant="destructive">Delete knowledge base</Button>}
            title={`Delete “${kb.name}”?`} description="All documents, files, chunks and embeddings in it are permanently deleted."
            onConfirm={async () => { await api(`/knowledge-bases/${kb.id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["kbs"] }); router.replace("/knowledge-bases"); }}
          />
        )}
      </div>
    </div>
  );
}

function KbDetail() {
  const { id } = useParams<{ id: string }>();
  const sp = useSearchParams();
  const router = useRouter();
  const qc = useQueryClient();
  const { canWrite } = useAuth();
  const [upload, setUpload] = useState(false);
  const tab = (TABS as readonly string[]).includes(sp.get("tab") ?? "") ? sp.get("tab")! : "overview";
  useDocumentEvents();
  const kb = useQuery({ queryKey: ["kb", id], queryFn: () => api<KnowledgeBase>(`/knowledge-bases/${id}`), refetchInterval: (q) => (q.state.data?.stats?.processing_count ? 3000 : false) });
  useEffect(() => { if (kb.data) document.title = `${kb.data.name} · DocuMind AI`; }, [kb.data]);
  const reindex = useMutation({
    mutationFn: () => api<{ message: string }>(`/knowledge-bases/${id}/reindex`, { method: "POST" }),
    onSuccess: (r) => { toast.success(r.message); qc.invalidateQueries({ queryKey: ["kb", id] }); qc.invalidateQueries({ queryKey: ["documents"] }); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (kb.isError) return <ErrorState error={kb.error} onRetry={() => kb.refetch()} />;
  if (kb.isPending) return <LoadingRows rows={6} />;
  const k = kb.data;
  const s = k.stats!;
  return (
    <div>
      <Link href="/knowledge-bases" className="mb-2 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="size-4" /> Knowledge bases</Link>
      <PageHeader
        title={k.name}
        description={k.description || undefined}
        actions={<>
          <StatusBadge status={k.status} />
          {k.is_demo && <Badge variant="outline">demo · fictional</Badge>}
          {canWrite && k.status === "active" && <Button onClick={() => setUpload(true)}><Upload className="size-4" /> Upload</Button>}
        </>}
      />
      {k.status === "archived" && <Alert className="mb-4"><AlertTitle>Archived</AlertTitle><AlertDescription>This knowledge base is read-only and excluded from workspace-wide search unless selected explicitly. Restore it in the list view to add documents.</AlertDescription></Alert>}
      <Tabs value={tab} onValueChange={(v) => router.replace(`/knowledge-bases/${id}?tab=${v}`)}>
        <TabsList className="mb-4 flex h-auto w-full flex-wrap justify-start">
          {TABS.map((t) => <TabsTrigger key={t} value={t} className="capitalize">{t}</TabsTrigger>)}
        </TabsList>
        <TabsContent value="overview" className="space-y-4">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <StatCard label="Documents" value={s.document_count} hint={`${s.completed_count} ready · ${s.processing_count} processing · ${s.failed_count} failed`} />
            <StatCard label="Chunks" value={s.chunk_count.toLocaleString()} />
            <StatCard label="Pages" value={s.page_count} />
            <StatCard label="Storage" value={bytes(s.total_bytes)} />
          </div>
          <Card>
            <CardHeader className="flex-row items-center justify-between"><CardTitle className="text-base">Configuration</CardTitle>
              {canWrite && <ConfirmAction trigger={<Button variant="outline" size="sm" disabled={reindex.isPending}><RefreshCcw className="size-4" /> Re-index all</Button>} title="Re-index all documents?" description="Every document is re-parsed, re-chunked and re-embedded with the current settings." confirmLabel="Re-index" destructive={false} onConfirm={() => reindex.mutateAsync()} />}
            </CardHeader>
            <CardContent>
              <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
                <div><dt className="text-muted-foreground">Embedding model</dt><dd>{k.embedding_model} <span className="text-muted-foreground">({k.embedding_dim}d, {k.embedding_provider})</span></dd></div>
                <div><dt className="text-muted-foreground">Chunking</dt><dd className="capitalize">{k.chunking_config.strategy.replace("_", "-")} · {k.chunking_config.chunk_size} tokens · overlap {k.chunking_config.chunk_overlap}</dd></div>
                <div><dt className="text-muted-foreground">Retrieval</dt><dd className="capitalize">{k.retrieval_config.method} · top {k.retrieval_config.top_k}{k.retrieval_config.rerank ? " · rerank" : ""}{k.retrieval_config.use_mmr ? " · MMR" : ""}</dd></div>
                <div><dt className="text-muted-foreground">Updated</dt><dd>{relative(k.updated_at)}</dd></div>
                <div className="sm:col-span-2"><dt className="text-muted-foreground">Instructions</dt><dd className="whitespace-pre-wrap">{k.instructions || "—"}</dd></div>
              </dl>
            </CardContent>
          </Card>
        </TabsContent>
        <TabsContent value="documents"><DocumentTable kbId={k.id} onUpload={canWrite ? () => setUpload(true) : undefined} /></TabsContent>
        <TabsContent value="chat"><KbChat kb={k} /></TabsContent>
        <TabsContent value="search"><SearchPanel fixedKbId={k.id} /></TabsContent>
        <TabsContent value="analytics"><AnalyticsView kbId={k.id} /></TabsContent>
        <TabsContent value="evaluation"><KbEvaluation kb={k} /></TabsContent>
        <TabsContent value="settings"><KbSettings key={k.updated_at} kb={k} /></TabsContent>
      </Tabs>
      <UploadDialog open={upload} onOpenChange={setUpload} defaultKbId={k.id} />
    </div>
  );
}

export default function Page() {
  return <Suspense fallback={<LoadingRows rows={6} />}><KbDetail /></Suspense>;
}
