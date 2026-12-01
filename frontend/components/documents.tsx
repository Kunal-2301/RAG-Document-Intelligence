"use client";

import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileUp, Loader2, MoreHorizontal, RefreshCcw, RotateCw, Square, Trash2, Upload, X } from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { ConfirmAction, EmptyState, ErrorState, LoadingRows, StatusBadge, useKnowledgeBases } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Progress } from "@/components/ui/progress";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, uploadWithProgress } from "@/lib/api";
import { useAuth, useWorkspaceId } from "@/lib/auth";
import { bytes, errorMessage, ms, relative } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { DocumentItem, Paged } from "@/types/api";

const ACCEPT = ".pdf,.docx,.xlsx,.pptx,.txt,.md,.markdown,.csv,.html,.htm,.png,.jpg,.jpeg,.tif,.tiff";

export function UploadDialog({ open, onOpenChange, defaultKbId }: { open: boolean; onOpenChange: (o: boolean) => void; defaultKbId?: string }) {
  const kbs = useKnowledgeBases("active");
  const qc = useQueryClient();
  const [kbId, setKbId] = useState<string | undefined>(defaultKbId);
  const [files, setFiles] = useState<File[]>([]);
  const [progress, setProgress] = useState<number | null>(null);
  const [drag, setDrag] = useState(false);
  const [errors, setErrors] = useState<{ file_name: string | null; message: string }[]>([]);
  const input = useRef<HTMLInputElement>(null);
  const selectedKb = kbId ?? (kbs.data?.length === 1 ? kbs.data[0].id : undefined);

  const add = (list: FileList | null) => {
    if (!list) return;
    setFiles((prev) => [...prev, ...Array.from(list)].slice(0, 20));
  };

  const submit = async () => {
    if (!selectedKb || !files.length) return;
    const form = new FormData();
    form.append("knowledge_base_id", selectedKb);
    files.forEach((f) => form.append("files", f));
    setProgress(0);
    setErrors([]);
    try {
      const res = await uploadWithProgress(form, setProgress);
      if (res.uploaded.length) toast.success(`${res.uploaded.length} file(s) uploaded and queued for processing`);
      setErrors(res.errors);
      qc.invalidateQueries({ queryKey: ["documents"] });
      qc.invalidateQueries({ queryKey: ["kbs"] });
      if (!res.errors.length) {
        setFiles([]);
        onOpenChange(false);
      } else {
        setFiles((prev) => prev.filter((f) => res.errors.some((e: { file_name: string }) => e.file_name === f.name)));
      }
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setProgress(null);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => progress === null && onOpenChange(o)}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Upload documents</DialogTitle>
          <DialogDescription>PDF, DOCX, XLSX, PPTX, CSV, HTML, Markdown, text and images (OCR). Up to 20 files, 50 MB each.</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <Select value={selectedKb} onValueChange={setKbId}>
            <SelectTrigger className="w-full" aria-label="Knowledge base"><SelectValue placeholder="Choose a knowledge base" /></SelectTrigger>
            <SelectContent>
              {kbs.data?.map((k) => <SelectItem key={k.id} value={k.id}>{k.name}</SelectItem>)}
            </SelectContent>
          </Select>
          {kbs.data?.length === 0 && <p className="text-sm text-muted-foreground">Create a knowledge base first.</p>}
          <div
            role="button"
            tabIndex={0}
            onClick={() => input.current?.click()}
            onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current?.click()}
            onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
            onDragLeave={() => setDrag(false)}
            onDrop={(e) => { e.preventDefault(); setDrag(false); add(e.dataTransfer.files); }}
            className={cn("flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-4 py-8 text-center transition-colors", drag ? "border-primary bg-accent/50" : "hover:border-primary/50")}
          >
            <FileUp className="mb-2 size-7 text-muted-foreground" />
            <p className="text-sm font-medium">Drop files here or click to browse</p>
            <input ref={input} type="file" multiple accept={ACCEPT} className="hidden" onChange={(e) => { add(e.target.files); e.target.value = ""; }} />
          </div>
          {files.length > 0 && (
            <ul className="max-h-40 space-y-1 overflow-y-auto text-sm">
              {files.map((f, i) => (
                <li key={`${f.name}-${i}`} className="flex items-center justify-between gap-2 rounded-md border px-2 py-1">
                  <span className="truncate">{f.name}</span>
                  <span className="flex items-center gap-2 text-xs text-muted-foreground">
                    {bytes(f.size)}
                    <button type="button" aria-label={`Remove ${f.name}`} onClick={() => setFiles(files.filter((_, j) => j !== i))} disabled={progress !== null}><X className="size-3.5" /></button>
                  </span>
                </li>
              ))}
            </ul>
          )}
          {progress !== null && (
            <div className="space-y-1">
              <Progress value={progress * 100} />
              <p className="text-xs text-muted-foreground">{progress < 1 ? `Uploading… ${Math.round(progress * 100)}%` : "Validating and queueing…"}</p>
            </div>
          )}
          {errors.length > 0 && (
            <ul role="alert" className="space-y-1 rounded-md border border-destructive/30 bg-destructive/5 p-2 text-xs text-destructive">
              {errors.map((e, i) => <li key={i}><strong>{e.file_name}</strong>: {e.message}</li>)}
            </ul>
          )}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={progress !== null}>Cancel</Button>
          <Button onClick={submit} disabled={!selectedKb || !files.length || progress !== null}>
            {progress !== null ? <Loader2 className="size-4 animate-spin" /> : <Upload className="size-4" />} Upload {files.length || ""}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function DocumentActions({ doc, onDeleted }: { doc: DocumentItem; onDeleted?: () => void }) {
  const qc = useQueryClient();
  const { canWrite } = useAuth();
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["documents"] });
    qc.invalidateQueries({ queryKey: ["document", doc.id] });
  };
  const act = async (path: string, ok: string) => {
    try {
      await api(`/documents/${doc.id}/${path}`, { method: "POST" });
      toast.success(ok);
      refresh();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };
  const busy = !["completed", "failed", "cancelled"].includes(doc.status);
  if (!canWrite) return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon-sm" aria-label={`Actions for ${doc.title}`}><MoreHorizontal className="size-4" /></Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        {doc.status === "failed" || doc.status === "cancelled" ? (
          <DropdownMenuItem onSelect={() => act("retry", "Retry queued")}><RotateCw className="size-4" /> Retry processing</DropdownMenuItem>
        ) : (
          <DropdownMenuItem disabled={busy} onSelect={() => act("reprocess", "Re-processing queued")}><RefreshCcw className="size-4" /> Reprocess</DropdownMenuItem>
        )}
        {busy && <DropdownMenuItem onSelect={() => act("cancel", "Cancellation requested")}><Square className="size-4" /> Cancel processing</DropdownMenuItem>}
        <DropdownMenuSeparator />
        <ConfirmAction
          trigger={<DropdownMenuItem onSelect={(e) => e.preventDefault()} className="text-destructive"><Trash2 className="size-4" /> Delete</DropdownMenuItem>}
          title={`Delete “${doc.title}”?`}
          description="The original file, extracted text, chunks, embeddings and search index entries are permanently removed. Citations to it in past answers are scrubbed."
          onConfirm={async () => {
            await api(`/documents/${doc.id}`, { method: "DELETE" });
            toast.success("Document deleted");
            refresh();
            qc.invalidateQueries({ queryKey: ["kbs"] });
            onDeleted?.();
          }}
        />
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function DocumentTable({ kbId, onUpload }: { kbId?: string; onUpload?: () => void }) {
  const ws = useWorkspaceId();
  const kbs = useKnowledgeBases();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("all");
  const [type, setType] = useState("all");
  const [kb, setKb] = useState(kbId ?? "all");
  const [sort, setSort] = useState("created_desc");
  const [page, setPage] = useState(1);
  const pageSize = 20;
  const query = useQuery({
    queryKey: ["documents", ws, { q, status, type, kb, sort, page }],
    queryFn: () => api<Paged<DocumentItem>>("/documents", {
      query: { workspace_id: ws, q, status: status === "all" ? undefined : status, file_type: type === "all" ? undefined : type,
               knowledge_base_id: kb === "all" ? undefined : kb, sort, page, page_size: pageSize },
    }),
    placeholderData: keepPreviousData,
    refetchInterval: (s) => (s.state.data?.items.some((d) => !["completed", "failed", "cancelled"].includes(d.status)) ? 2500 : false),
  });
  const pages = Math.max(1, Math.ceil((query.data?.total ?? 0) / pageSize));

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        <Input aria-label="Search documents" placeholder="Search by title or file name…" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} className="w-full sm:w-64" />
        {!kbId && (
          <Select value={kb} onValueChange={(v) => { setKb(v); setPage(1); }}>
            <SelectTrigger aria-label="Knowledge base filter" className="w-44"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All knowledge bases</SelectItem>
              {kbs.data?.map((k) => <SelectItem key={k.id} value={k.id}>{k.name}</SelectItem>)}
            </SelectContent>
          </Select>
        )}
        <Select value={status} onValueChange={(v) => { setStatus(v); setPage(1); }}>
          <SelectTrigger aria-label="Status filter" className="w-36"><SelectValue /></SelectTrigger>
          <SelectContent>
            {["all", "completed", "processing", "failed", "cancelled"].map((s) => <SelectItem key={s} value={s} className="capitalize">{s === "all" ? "Any status" : s}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select value={type} onValueChange={(v) => { setType(v); setPage(1); }}>
          <SelectTrigger aria-label="Type filter" className="w-32"><SelectValue /></SelectTrigger>
          <SelectContent>
            {["all", "pdf", "docx", "xlsx", "pptx", "csv", "html", "md", "txt", "png", "jpg"].map((t) => <SelectItem key={t} value={t}>{t === "all" ? "Any type" : t.toUpperCase()}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select value={sort} onValueChange={setSort}>
          <SelectTrigger aria-label="Sort" className="w-40"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="created_desc">Newest first</SelectItem>
            <SelectItem value="created_asc">Oldest first</SelectItem>
            <SelectItem value="title">Title A–Z</SelectItem>
            <SelectItem value="size_desc">Largest first</SelectItem>
            <SelectItem value="status">Status</SelectItem>
          </SelectContent>
        </Select>
      </div>
      {query.isError ? <ErrorState error={query.error} onRetry={() => query.refetch()} /> : query.isPending ? <LoadingRows rows={6} /> : query.data.items.length === 0 ? (
        <EmptyState title={q || status !== "all" || type !== "all" ? "No documents match these filters" : "No documents yet"} description="Upload files to build your knowledge base." action={onUpload && <Button size="sm" onClick={onUpload}><Upload className="size-4" /> Upload</Button>} />
      ) : (
        <div className="overflow-x-auto rounded-xl border bg-card">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Document</TableHead>
                {!kbId && <TableHead className="hidden md:table-cell">Knowledge base</TableHead>}
                <TableHead>Status</TableHead>
                <TableHead className="hidden sm:table-cell text-right">Pages</TableHead>
                <TableHead className="hidden sm:table-cell text-right">Chunks</TableHead>
                <TableHead className="hidden lg:table-cell text-right">Size</TableHead>
                <TableHead className="hidden lg:table-cell text-right">Processing</TableHead>
                <TableHead className="hidden md:table-cell">Added</TableHead>
                <TableHead className="w-10"><span className="sr-only">Actions</span></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {query.data.items.map((d) => (
                <TableRow key={d.id}>
                  <TableCell className="max-w-72">
                    <Link href={`/documents/${d.id}`} className="block truncate font-medium hover:underline">{d.title}</Link>
                    <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
                      <Badge variant="secondary" className="px-1 py-0 text-[0.65rem] uppercase">{d.file_type}</Badge>
                      <span className="truncate">{d.file_name}</span>
                      {d.is_demo && <Badge variant="outline" className="px-1 py-0 text-[0.65rem]">demo</Badge>}
                    </span>
                    {d.error && <span className="block truncate text-xs text-destructive" title={d.error}>{d.error}</span>}
                  </TableCell>
                  {!kbId && <TableCell className="hidden max-w-40 truncate md:table-cell">{d.knowledge_base_name}</TableCell>}
                  <TableCell><StatusBadge status={d.status} progress={d.progress} /></TableCell>
                  <TableCell className="hidden text-right tabular-nums sm:table-cell">{d.page_count || "—"}</TableCell>
                  <TableCell className="hidden text-right tabular-nums sm:table-cell">{d.chunk_count}</TableCell>
                  <TableCell className="hidden text-right tabular-nums lg:table-cell">{bytes(d.size_bytes)}</TableCell>
                  <TableCell className="hidden text-right tabular-nums lg:table-cell">{ms(d.processing_ms)}</TableCell>
                  <TableCell className="hidden text-muted-foreground md:table-cell">{relative(d.created_at)}</TableCell>
                  <TableCell><DocumentActions doc={d} /></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {pages > 1 && (
        <div className="flex items-center justify-end gap-2 text-sm">
          <span className="text-muted-foreground">Page {page} of {pages} · {query.data?.total} documents</span>
          <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
          <Button variant="outline" size="sm" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</Button>
        </div>
      )}
    </div>
  );
}
