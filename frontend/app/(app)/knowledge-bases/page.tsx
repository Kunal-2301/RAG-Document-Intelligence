"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Archive, ArchiveRestore, Library, Loader2, MoreHorizontal, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { ConfirmAction, EmptyState, ErrorState, Field, LoadingRows, PageHeader, StatusBadge, useKnowledgeBases } from "@/components/common";
import { ChunkingConfigForm, DEFAULT_CHUNKING } from "@/components/config-forms";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { useAuth, useWorkspaceId } from "@/lib/auth";
import { bytes, errorMessage, relative } from "@/lib/format";
import type { ChunkingConfig, KnowledgeBase } from "@/types/api";

function CreateKbDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const ws = useWorkspaceId();
  const router = useRouter();
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [instructions, setInstructions] = useState("");
  const [chunking, setChunking] = useState<ChunkingConfig>(DEFAULT_CHUNKING);
  const m = useMutation({
    mutationFn: () => api<KnowledgeBase>("/knowledge-bases", { json: { workspace_id: ws, name, description, instructions, chunking_config: chunking } }),
    onSuccess: (kb) => {
      qc.invalidateQueries({ queryKey: ["kbs"] });
      toast.success("Knowledge base created");
      onOpenChange(false);
      router.push(`/knowledge-bases/${kb.id}?tab=documents`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>New knowledge base</DialogTitle>
          <DialogDescription>A collection of documents with its own instructions, chunking and retrieval settings.</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <Field label="Name" htmlFor="kb-name"><Input id="kb-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={160} placeholder="e.g. Customer contracts" /></Field>
          <Field label="Description" htmlFor="kb-desc"><Textarea id="kb-desc" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={4000} rows={2} /></Field>
          <Field label="Answering instructions" htmlFor="kb-ins" hint="Applied to every answer from this knowledge base (e.g. “cite clause numbers”). Lower priority than the system's safety rules.">
            <Textarea id="kb-ins" value={instructions} onChange={(e) => setInstructions(e.target.value)} maxLength={8000} rows={3} />
          </Field>
          <ChunkingConfigForm value={chunking} onChange={setChunking} />
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button disabled={!name.trim() || m.isPending} onClick={() => m.mutate()}>{m.isPending && <Loader2 className="size-4 animate-spin" />} Create</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export default function KnowledgeBasesPage() {
  const kbs = useKnowledgeBases();
  const { canWrite, canManage } = useAuth();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const setStatus = async (kb: KnowledgeBase, status: "active" | "archived") => {
    try {
      await api(`/knowledge-bases/${kb.id}`, { method: "PATCH", json: { status } });
      qc.invalidateQueries({ queryKey: ["kbs"] });
      toast.success(status === "archived" ? "Archived (read-only, excluded from default search)" : "Restored");
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };
  return (
    <div>
      <PageHeader
        title="Knowledge bases"
        description="Organise documents into collections with their own instructions and retrieval settings."
        actions={canWrite && <Button onClick={() => setOpen(true)}><Plus className="size-4" /> New knowledge base</Button>}
      />
      {kbs.isError ? <ErrorState error={kbs.error} onRetry={() => kbs.refetch()} /> : kbs.isPending ? <LoadingRows rows={4} /> : kbs.data.length === 0 ? (
        <EmptyState icon={<Library className="size-8" />} title="No knowledge bases yet" description="Create one, then upload documents to it — or load the demo data from the dashboard." action={canWrite && <Button onClick={() => setOpen(true)}><Plus className="size-4" /> Create knowledge base</Button>} />
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {kbs.data.map((kb) => (
            <div key={kb.id} className="flex flex-col rounded-xl border bg-card p-4 transition-colors hover:border-primary/30">
              <div className="flex items-start justify-between gap-2">
                <Link href={`/knowledge-bases/${kb.id}`} className="min-w-0">
                  <h2 className="truncate font-medium hover:underline">{kb.name}</h2>
                  <p className="mt-0.5 line-clamp-2 text-sm text-muted-foreground">{kb.description || "No description"}</p>
                </Link>
                {canWrite && (
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild><Button variant="ghost" size="icon-sm" aria-label={`Actions for ${kb.name}`}><MoreHorizontal className="size-4" /></Button></DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      {kb.status === "active"
                        ? <DropdownMenuItem onSelect={() => setStatus(kb, "archived")}><Archive className="size-4" /> Archive</DropdownMenuItem>
                        : <DropdownMenuItem onSelect={() => setStatus(kb, "active")}><ArchiveRestore className="size-4" /> Restore</DropdownMenuItem>}
                      {canManage && (
                        <>
                          <DropdownMenuSeparator />
                          <ConfirmAction
                            trigger={<DropdownMenuItem onSelect={(e) => e.preventDefault()} className="text-destructive"><Trash2 className="size-4" /> Delete</DropdownMenuItem>}
                            title={`Delete “${kb.name}”?`}
                            description={`All ${kb.stats?.document_count ?? 0} documents, their files, chunks and embeddings will be permanently deleted.`}
                            onConfirm={async () => {
                              await api(`/knowledge-bases/${kb.id}`, { method: "DELETE" });
                              qc.invalidateQueries({ queryKey: ["kbs"] });
                              toast.success("Knowledge base deleted");
                            }}
                          />
                        </>
                      )}
                    </DropdownMenuContent>
                  </DropdownMenu>
                )}
              </div>
              <div className="mt-3 flex flex-wrap gap-1.5">
                <StatusBadge status={kb.status} />
                {kb.is_demo && <Badge variant="outline">demo · fictional</Badge>}
                <Badge variant="secondary" className="font-normal">{kb.chunking_config.strategy.replace("_", "-")} chunking</Badge>
              </div>
              <dl className="mt-auto grid grid-cols-3 gap-2 pt-4 text-center text-xs">
                <div><dt className="text-muted-foreground">Documents</dt><dd className="text-base font-semibold tabular-nums">{kb.stats?.document_count ?? 0}</dd></div>
                <div><dt className="text-muted-foreground">Chunks</dt><dd className="text-base font-semibold tabular-nums">{kb.stats?.chunk_count ?? 0}</dd></div>
                <div><dt className="text-muted-foreground">Size</dt><dd className="text-base font-semibold tabular-nums">{bytes(kb.stats?.total_bytes)}</dd></div>
              </dl>
              <p className="mt-3 text-xs text-muted-foreground">Updated {relative(kb.updated_at)}{kb.stats?.processing_count ? ` · ${kb.stats.processing_count} processing` : ""}{kb.stats?.failed_count ? ` · ${kb.stats.failed_count} failed` : ""}</p>
            </div>
          ))}
        </div>
      )}
      <CreateKbDialog open={open} onOpenChange={setOpen} />
    </div>
  );
}
