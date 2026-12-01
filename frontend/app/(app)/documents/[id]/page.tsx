"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, ChevronLeft, ChevronRight, Download, Loader2, MessagesSquare, Pencil, Search, Sparkles, Upload, ZoomIn, ZoomOut } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import { EmptyState, ErrorState, LoadingRows, PageHeader, StatusBadge } from "@/components/common";
import { DocumentActions } from "@/components/documents";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api, apiFetch, blobUrl, download } from "@/lib/api";
import { useAuth, useWorkspaceId } from "@/lib/auth";
import { bytes, dateTime, errorMessage, ms } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { Chunk, Conversation, DocumentItem, Job, PageText, Paged, SearchResult } from "@/types/api";

function PdfPage({ docId, page, chunkId, zoom }: { docId: string; page: number; chunkId: string | null; zoom: number }) {
  const marker = useRef<HTMLSpanElement>(null);
  const q = useQuery({
    queryKey: ["page-img", docId, page, chunkId, zoom],
    queryFn: () => blobUrl(`/documents/${docId}/pages/${page}/render`, { highlight_chunk: chunkId, zoom }),
    staleTime: 60_000,
  });
  useEffect(() => () => { if (q.data) URL.revokeObjectURL(q.data.url); }, [q.data]);
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (q.isPending) return <Skeleton className="aspect-[1/1.41] w-full max-w-3xl" />;
  const hits = Number(q.data.headers.get("x-highlight-count") ?? 0);
  const y = Number(q.data.headers.get("x-highlight-y") ?? 0);
  return (
    <div className="space-y-2">
      {chunkId && <p className="text-xs text-muted-foreground">{hits ? `Cited passage highlighted (${hits} region${hits > 1 ? "s" : ""}).` : "The cited passage could not be located visually on this page; see the extracted text tab."}</p>}
      <div className="relative w-full max-w-3xl">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={q.data.url}
          alt={`Page ${page}`}
          className="w-full rounded-md border bg-white shadow-sm"
          onLoad={() => { if (hits) marker.current?.scrollIntoView({ block: "center", behavior: "smooth" }); }}
        />
        {hits > 0 && <span ref={marker} aria-hidden className="pointer-events-none absolute left-0 h-px w-px" style={{ top: `${y * 100}%` }} />}
      </div>
    </div>
  );
}

function TextView({ docId, page, chunk }: { docId: string; page: number; chunk: Chunk | undefined }) {
  const q = useQuery({ queryKey: ["pages", docId, page], queryFn: () => api<PageText[]>(`/documents/${docId}/pages`, { query: { page_from: page, limit: 1 } }) });
  const ref = useRef<HTMLElement>(null);
  useEffect(() => { ref.current?.scrollIntoView({ block: "center", behavior: "smooth" }); }, [q.data, chunk]);
  if (q.isPending) return <LoadingRows rows={8} />;
  const p = q.data?.[0];
  if (!p) return <EmptyState title="No extracted text for this page" />;
  const needle = chunk?.content.split("\n").find((l) => l.trim().length > 20)?.trim().slice(0, 160);
  const i = needle ? p.text.indexOf(needle) : -1;
  return (
    <div className="max-w-3xl rounded-lg border bg-card p-4">
      {p.is_ocr && <Badge variant="outline" className="mb-2">OCR text · confidence {p.ocr_confidence ?? "n/a"}</Badge>}
      <pre className="whitespace-pre-wrap font-sans text-sm leading-relaxed">
        {i < 0 ? p.text : (<>{p.text.slice(0, i)}<mark ref={ref} className="hl">{p.text.slice(i, i + (chunk?.content.length ?? needle!.length))}</mark>{p.text.slice(i + (chunk?.content.length ?? needle!.length))}</>)}
      </pre>
      {chunk && i < 0 && (
        <div className="mt-4 rounded-md border border-primary/30 bg-accent/40 p-3 text-sm">
          <p className="mb-1 text-xs font-medium text-primary">Cited chunk</p>
          <p className="whitespace-pre-wrap">{chunk.content}</p>
        </div>
      )}
    </div>
  );
}

function InDocSearch({ doc, onJump }: { doc: DocumentItem; onJump: (page: number | null, chunkId: string) => void }) {
  const ws = useWorkspaceId();
  const [q, setQ] = useState("");
  const m = useMutation({ mutationFn: () => api<{ results: SearchResult[] }>("/search", { json: { workspace_id: ws, query: q, knowledge_base_ids: [doc.knowledge_base_id], top_k: 8, filters: { document_ids: [doc.id] } } }) });
  return (
    <div className="space-y-2">
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (q.trim()) m.mutate(); }}>
        <Input aria-label="Search within document" placeholder="Search within this document…" value={q} onChange={(e) => setQ(e.target.value)} className="h-8" />
        <Button size="sm" type="submit" disabled={m.isPending}><Search className="size-4" /></Button>
      </form>
      {m.data && (m.data.results.length === 0 ? <p className="text-xs text-muted-foreground">No matches.</p> : (
        <ul className="max-h-80 space-y-1 overflow-y-auto">
          {m.data.results.map((r) => (
            <li key={r.chunk_id}>
              <button type="button" onClick={() => onJump(r.page, r.chunk_id)} className="w-full rounded-md border p-2 text-left text-xs hover:bg-muted">
                <span className="font-medium">{r.location}</span>
                <span className="line-clamp-2 text-muted-foreground">{r.excerpt}</span>
              </button>
            </li>
          ))}
        </ul>
      ))}
    </div>
  );
}

function ChunksTab({ docId }: { docId: string }) {
  const [page, setPage] = useState(1);
  const q = useQuery({ queryKey: ["chunks", docId, page], queryFn: () => api<Paged<Chunk>>(`/documents/${docId}/chunks`, { query: { page, page_size: 25 } }), placeholderData: keepPreviousData });
  if (q.isPending) return <LoadingRows />;
  if (q.isError) return <ErrorState error={q.error} />;
  const pages = Math.ceil(q.data.total / 25);
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">{q.data.total} chunks</p>
      {q.data.items.map((c) => (
        <div key={c.id} id={`chunk-${c.id}`} className={cn("rounded-lg border bg-card p-3", !c.is_retrievable && "opacity-70")}>
          <div className="mb-1.5 flex flex-wrap items-center gap-1.5 text-xs">
            <Badge variant="outline" className="tabular-nums">#{c.chunk_index}</Badge>
            <Badge variant="secondary">{c.kind}</Badge>
            <Badge variant="secondary">{c.source_type}</Badge>
            {c.page_start && <span className="text-muted-foreground">p. {c.page_start}{c.page_end !== c.page_start ? `–${c.page_end}` : ""}</span>}
            <span className="text-muted-foreground">{c.token_count} tokens</span>
            {c.chunk_metadata.sheet && <span className="text-muted-foreground">sheet “{c.chunk_metadata.sheet}” rows {c.chunk_metadata.row_start}–{c.chunk_metadata.row_end}</span>}
            {!c.is_retrievable && <Badge variant="outline">parent (context only)</Badge>}
            {c.chunk_metadata.injection_flags && <Badge variant="outline" className="gap-1 border-warning/40 text-[oklch(0.5_0.12_70)]"><AlertTriangle className="size-3" /> {c.chunk_metadata.injection_flags.join(", ")}</Badge>}
          </div>
          {c.section && <p className="mb-1 text-xs font-medium text-muted-foreground">{c.section}</p>}
          {c.context && <p className="mb-1 rounded bg-accent/40 px-2 py-1 text-xs italic">Context: {c.context}</p>}
          <pre className="max-h-48 overflow-y-auto whitespace-pre-wrap font-sans text-sm">{c.content}</pre>
        </div>
      ))}
      {pages > 1 && (
        <div className="flex justify-end gap-2">
          <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
          <span className="self-center text-sm text-muted-foreground">{page}/{pages}</span>
          <Button variant="outline" size="sm" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</Button>
        </div>
      )}
    </div>
  );
}

function DocumentView() {
  const { id } = useParams<{ id: string }>();
  const sp = useSearchParams();
  const router = useRouter();
  const ws = useWorkspaceId();
  const qc = useQueryClient();
  const { canWrite } = useAuth();
  const chunkId = sp.get("chunk");
  const [pageState, setPage] = useState<number | null>(Number(sp.get("page")) || null);
  const [zoom, setZoom] = useState(1.4);
  const [tab, setTab] = useState(chunkId ? "viewer" : sp.get("tab") ?? "viewer");
  const [edit, setEdit] = useState(false);
  const [title, setTitle] = useState("");
  const newVersion = useRef<HTMLInputElement>(null);

  const doc = useQuery({
    queryKey: ["document", id],
    queryFn: () => api<DocumentItem>(`/documents/${id}`),
    refetchInterval: (q) => (q.state.data && !["completed", "failed", "cancelled"].includes(q.state.data.status) ? 2000 : false),
  });
  const chunk = useQuery({ queryKey: ["chunk", id, chunkId], queryFn: () => api<Chunk>(`/documents/${id}/chunks/${chunkId}`), enabled: !!chunkId });
  const jobs = useQuery({ queryKey: ["jobs", id], queryFn: () => api<Job[]>(`/documents/${id}/jobs`), enabled: tab === "processing", refetchInterval: 3000 });
  const versions = useQuery({ queryKey: ["versions", id], queryFn: () => api<{ id: string; version: number; file_name: string; size_bytes: number; created_at: string }[]>(`/documents/${id}/versions`), enabled: tab === "versions" });
  const pagesQ = useQuery({ queryKey: ["all-pages", id], queryFn: () => api<PageText[]>(`/documents/${id}/pages`, { query: { limit: 200 } }), enabled: tab === "text" });

  const page = pageState ?? chunk.data?.page_start ?? 1;
  const d = doc.data;
  const pageCount = useMemo(() => (d?.page_count || 1), [d]);

  const ask = useMutation({
    mutationFn: () => api<Conversation>("/chat/conversations", { json: { workspace_id: ws, document_ids: [id], title: `About ${d?.title}` } }),
    onSuccess: (c) => router.push(`/chat/${c.id}`),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const rename = useMutation({
    mutationFn: () => api(`/documents/${id}`, { method: "PATCH", json: { title } }),
    onSuccess: () => { setEdit(false); qc.invalidateQueries({ queryKey: ["document", id] }); toast.success("Renamed"); },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (doc.isError) return <ErrorState error={doc.error} onRetry={() => doc.refetch()} />;
  if (doc.isPending) return <LoadingRows rows={8} />;
  const doc_ = doc.data;
  const isPdf = doc_.file_type === "pdf";
  const meta = doc_.doc_metadata ?? {};
  const unit = meta.page_unit === "slide" ? "Slide" : meta.page_unit === "sheet" ? "Sheet" : "Page";
  const jump = (p: number | null, cid: string) => { if (p) setPage(p); setTab("viewer"); router.replace(`/documents/${id}?${new URLSearchParams({ ...(p ? { page: String(p) } : {}), chunk: cid })}`); };

  return (
    <div>
      <Link href="/documents" className="mb-2 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="size-4" /> Documents</Link>
      <PageHeader
        title={doc_.title}
        description={<span className="flex flex-wrap items-center gap-2">{doc_.file_name} · {bytes(doc_.size_bytes)} · {doc_.knowledge_base_name} {doc_.is_demo && <Badge variant="outline">demo · fictional</Badge>}</span>}
        actions={<>
          <StatusBadge status={doc_.status} progress={doc_.progress} />
          {canWrite && <Button variant="ghost" size="icon-sm" aria-label="Rename" onClick={() => { setTitle(doc_.title); setEdit(true); }}><Pencil className="size-4" /></Button>}
          <Button variant="outline" size="sm" onClick={() => download(`/documents/${id}/file`, undefined, doc_.file_name).catch((e) => toast.error(errorMessage(e)))}><Download className="size-4" /> Original</Button>
          <Button variant="outline" size="sm" asChild><Link href={`/intelligence?tab=analysis&doc=${id}`}><Sparkles className="size-4" /> Analyze</Link></Button>
          <Button size="sm" disabled={doc_.status !== "completed" || ask.isPending} onClick={() => ask.mutate()}><MessagesSquare className="size-4" /> Ask about it</Button>
          <DocumentActions doc={doc_} onDeleted={() => router.replace("/documents")} />
        </>}
      />
      {doc_.error && <div role="alert" className="mb-4 rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">{doc_.error}</div>}
      {(meta.warnings ?? []).length > 0 && (
        <div className="mb-4 rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm">
          <p className="mb-1 flex items-center gap-1 font-medium"><AlertTriangle className="size-4" /> Processing notes</p>
          <ul className="list-disc pl-5 text-muted-foreground">{meta.warnings.map((w: string, i: number) => <li key={i}>{w}</li>)}</ul>
        </div>
      )}
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="mb-4 flex h-auto w-full flex-wrap justify-start">
          <TabsTrigger value="viewer">Viewer</TabsTrigger>
          <TabsTrigger value="text">Extracted text</TabsTrigger>
          <TabsTrigger value="chunks">Chunks ({doc_.chunk_count})</TabsTrigger>
          <TabsTrigger value="metadata">Metadata</TabsTrigger>
          <TabsTrigger value="processing">Processing</TabsTrigger>
          <TabsTrigger value="versions">Versions</TabsTrigger>
        </TabsList>
        <TabsContent value="viewer">
          {doc_.status !== "completed" && doc_.chunk_count === 0 ? <EmptyState title="The document is not processed yet" description="The viewer becomes available once extraction completes." /> : (
            <div className="grid gap-4 lg:grid-cols-[1fr_18rem]">
              <div className="space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Button variant="outline" size="icon-sm" aria-label="Previous page" disabled={page <= 1} onClick={() => setPage(page - 1)}><ChevronLeft className="size-4" /></Button>
                  <span className="text-sm tabular-nums">{unit} {page}{doc_.page_count ? ` of ${pageCount}` : ""}</span>
                  <Button variant="outline" size="icon-sm" aria-label="Next page" disabled={page >= pageCount} onClick={() => setPage(page + 1)}><ChevronRight className="size-4" /></Button>
                  {isPdf && <>
                    <Button variant="ghost" size="icon-sm" aria-label="Zoom out" onClick={() => setZoom(Math.max(0.8, zoom - 0.2))}><ZoomOut className="size-4" /></Button>
                    <Button variant="ghost" size="icon-sm" aria-label="Zoom in" onClick={() => setZoom(Math.min(2.6, zoom + 0.2))}><ZoomIn className="size-4" /></Button>
                  </>}
                  {chunkId && <Button variant="ghost" size="sm" onClick={() => router.replace(`/documents/${id}?page=${page}`)}>Clear highlight</Button>}
                </div>
                {isPdf ? <PdfPage docId={id} page={page} chunkId={chunk.data?.page_start === page || !chunk.data ? chunkId : null} zoom={zoom} /> : <TextView docId={id} page={page} chunk={chunk.data && (chunk.data.page_start ?? 1) === page ? chunk.data : undefined} />}
              </div>
              <aside className="space-y-4">
                <InDocSearch doc={doc_} onJump={jump} />
                {chunk.data && (
                  <div className="rounded-lg border bg-card p-3 text-sm">
                    <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Cited passage</p>
                    {chunk.data.section && <p className="mb-1 text-xs text-muted-foreground">{chunk.data.section}</p>}
                    <p className="max-h-60 overflow-y-auto whitespace-pre-wrap">{chunk.data.content}</p>
                  </div>
                )}
              </aside>
            </div>
          )}
        </TabsContent>
        <TabsContent value="text">
          {pagesQ.isPending ? <LoadingRows /> : (pagesQ.data ?? []).length === 0 ? <EmptyState title="No extracted text" /> : (
            <div className="space-y-3">
              {pagesQ.data!.map((p) => (
                <div key={p.page_number} className="rounded-lg border bg-card p-4">
                  <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                    <Badge variant="outline">{p.label ?? `${unit} ${p.page_number}`}</Badge>{p.char_count} chars
                    {p.is_ocr && <Badge variant="secondary">OCR {p.ocr_confidence ?? ""}</Badge>}
                    {p.quality?.empty && <Badge variant="secondary">empty</Badge>}
                  </div>
                  <pre className="max-h-96 overflow-y-auto whitespace-pre-wrap font-sans text-sm">{p.text || "(no text)"}</pre>
                </div>
              ))}
            </div>
          )}
        </TabsContent>
        <TabsContent value="chunks"><ChunksTab docId={id} /></TabsContent>
        <TabsContent value="metadata">
          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader><CardTitle className="text-base">Document</CardTitle></CardHeader>
              <CardContent>
                <dl className="grid grid-cols-[9rem_1fr] gap-y-1.5 text-sm">
                  {[["Type", doc_.file_type.toUpperCase()], ["MIME", doc_.mime_type], ["Author", doc_.author], ["Created (doc)", dateTime(doc_.doc_created_at)], ["Language", doc_.language], ["Pages", doc_.page_count || "—"], ["Chunks", doc_.chunk_count], ["Version", doc_.current_version], ["Uploaded", dateTime(doc_.created_at)], ["Processed", dateTime(doc_.processed_at)], ["Processing time", ms(doc_.processing_ms)], ["Embedding model", meta.embedding_model]].map(([k, v]) => (
                    <div key={String(k)} className="contents"><dt className="text-muted-foreground">{k}</dt><dd className="truncate">{v ?? "—"}</dd></div>
                  ))}
                </dl>
                {Object.keys(doc_.tags).length > 0 && <div className="mt-3 flex flex-wrap gap-1">{Object.entries(doc_.tags).map(([k, v]) => <Badge key={k} variant="secondary">{k}: {v}</Badge>)}</div>}
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle className="text-base">Extraction details</CardTitle></CardHeader>
              <CardContent><pre className="max-h-96 overflow-auto rounded-md bg-muted p-3 text-xs">{JSON.stringify(meta, null, 2)}</pre></CardContent>
            </Card>
          </div>
        </TabsContent>
        <TabsContent value="processing">
          {jobs.isPending ? <LoadingRows rows={3} /> : (
            <div className="space-y-3">
              {jobs.data?.map((j) => {
                const total = Object.values(j.stage_timings).reduce((a, b) => a + b, 0) || 1;
                return (
                  <div key={j.id} className="rounded-lg border bg-card p-3 text-sm">
                    <div className="flex flex-wrap items-center gap-2">
                      <StatusBadge status={j.status} progress={j.progress} />
                      <span className="text-muted-foreground">Attempt {j.attempt} · {j.kind} · started {dateTime(j.started_at)} · {ms(total)}</span>
                    </div>
                    {j.error && <p className="mt-2 text-destructive">{j.error}</p>}
                    {Object.keys(j.stage_timings).length > 0 && (
                      <div className="mt-3 space-y-1">
                        {Object.entries(j.stage_timings).map(([s, t]) => (
                          <div key={s} className="flex items-center gap-2 text-xs">
                            <span className="w-20 capitalize text-muted-foreground">{s}</span>
                            <div className="h-2 flex-1 rounded bg-muted"><div className="h-2 rounded bg-primary/70" style={{ width: `${Math.max(2, (t / total) * 100)}%` }} /></div>
                            <span className="w-16 text-right tabular-nums">{ms(t)}</span>
                          </div>
                        ))}
                      </div>
                    )}
                    {j.warnings.length > 0 && <ul className="mt-2 list-disc pl-5 text-xs text-muted-foreground">{j.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>}
                  </div>
                );
              })}
            </div>
          )}
        </TabsContent>
        <TabsContent value="versions">
          <div className="space-y-3">
            {canWrite && (
              <>
                <Button variant="outline" onClick={() => newVersion.current?.click()}><Upload className="size-4" /> Upload new version</Button>
                <input ref={newVersion} type="file" className="hidden" accept={`.${doc_.file_type}`} onChange={async (e) => {
                  const f = e.target.files?.[0];
                  e.target.value = "";
                  if (!f) return;
                  const form = new FormData();
                  form.append("file", f);
                  try {
                    await apiFetch(`/documents/${id}/versions`, { method: "POST", form });
                    toast.success("New version uploaded; re-processing");
                    qc.invalidateQueries({ queryKey: ["document", id] });
                    qc.invalidateQueries({ queryKey: ["versions", id] });
                  } catch (err) { toast.error(errorMessage(err)); }
                }} />
              </>
            )}
            <Table>
              <TableHeader><TableRow><TableHead>Version</TableHead><TableHead>File</TableHead><TableHead className="text-right">Size</TableHead><TableHead>Uploaded</TableHead></TableRow></TableHeader>
              <TableBody>
                {versions.data?.map((v) => (
                  <TableRow key={v.id}><TableCell>v{v.version}{v.version === doc_.current_version && <Badge variant="secondary" className="ml-2">current</Badge>}</TableCell><TableCell>{v.file_name}</TableCell><TableCell className="text-right">{bytes(v.size_bytes)}</TableCell><TableCell>{dateTime(v.created_at)}</TableCell></TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </TabsContent>
      </Tabs>
      <Dialog open={edit} onOpenChange={setEdit}>
        <DialogContent>
          <DialogHeader><DialogTitle>Rename document</DialogTitle></DialogHeader>
          <Input aria-label="Title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={400} />
          <DialogFooter><Button disabled={!title.trim() || rename.isPending} onClick={() => rename.mutate()}>{rename.isPending && <Loader2 className="size-4 animate-spin" />} Save</Button></DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

export default function Page() {
  return <Suspense fallback={<LoadingRows rows={8} />}><DocumentView /></Suspense>;
}
