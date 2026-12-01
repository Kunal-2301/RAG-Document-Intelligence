"use client";

import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, CircleDashed, Inbox, Loader2, ShieldAlert, XCircle } from "lucide-react";
import { useState, type ReactNode } from "react";
import { toast } from "sonner";

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Skeleton } from "@/components/ui/skeleton";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { api } from "@/lib/api";
import { useWorkspaceId } from "@/lib/auth";
import { errorMessage } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { DocumentItem, EvidenceLevel, KnowledgeBase, Paged } from "@/types/api";

export function PageHeader({ title, description, actions }: { title: string; description?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
      <div className="min-w-0">
        <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">{title}</h1>
        {description && <p className="mt-1 max-w-3xl text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function EmptyState({ icon, title, description, action }: { icon?: ReactNode; title: string; description?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed bg-card/50 px-6 py-12 text-center">
      <div className="mb-3 text-muted-foreground">{icon ?? <Inbox className="size-8" />}</div>
      <p className="font-medium">{title}</p>
      {description && <p className="mt-1 max-w-md text-sm text-muted-foreground">{description}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-center justify-center rounded-xl border border-destructive/30 bg-destructive/5 px-6 py-10 text-center">
      <AlertTriangle className="mb-2 size-7 text-destructive" />
      <p className="font-medium">Couldn&apos;t load this</p>
      <p className="mt-1 text-sm text-muted-foreground">{errorMessage(error)}</p>
      {onRetry && (
        <Button variant="outline" size="sm" className="mt-4" onClick={onRetry}>
          Try again
        </Button>
      )}
    </div>
  );
}

export function LoadingRows({ rows = 5, className }: { rows?: number; className?: string }) {
  return (
    <div className={cn("space-y-2", className)} aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }).map((_, i) => (
        <Skeleton key={i} className="h-12 w-full" />
      ))}
    </div>
  );
}

const STATUS_STYLES: Record<string, string> = {
  completed: "bg-success/12 text-success border-success/25",
  failed: "bg-destructive/10 text-destructive border-destructive/25",
  cancelled: "bg-muted text-muted-foreground",
  awaiting_approval: "bg-warning/15 text-[oklch(0.5_0.12_70)] border-warning/30",
  active: "bg-success/12 text-success border-success/25",
  archived: "bg-muted text-muted-foreground",
};

export function StatusBadge({ status, progress }: { status: string; progress?: number | null }) {
  const busy = ["queued", "uploading", "processing", "extracting", "chunking", "embedding", "indexing", "running", "streaming"].includes(status);
  const label = status.replace(/_/g, " ");
  return (
    <Badge variant="outline" className={cn("gap-1 font-normal capitalize", STATUS_STYLES[status] ?? (busy ? "bg-primary/8 text-primary border-primary/20" : ""))}>
      {busy && <Loader2 className="size-3 animate-spin" />}
      {status === "completed" && <CheckCircle2 className="size-3" />}
      {status === "failed" && <XCircle className="size-3" />}
      {label}
      {busy && progress != null && progress > 0 && <span className="tabular-nums">{Math.round(progress * 100)}%</span>}
    </Badge>
  );
}

const EVIDENCE: Record<EvidenceLevel, { cls: string; text: string }> = {
  strong: { cls: "bg-success/12 text-success border-success/25", text: "Two or more highly relevant passages support the answer and its citations validate." },
  moderate: { cls: "bg-primary/8 text-primary border-primary/20", text: "Relevant evidence exists but is limited or only partly validated." },
  weak: { cls: "bg-warning/15 text-[oklch(0.5_0.12_70)] border-warning/30", text: "Evidence is loosely related or citations could not be fully validated. Treat with caution." },
  insufficient: { cls: "bg-destructive/10 text-destructive border-destructive/25", text: "The selected documents do not contain enough evidence to answer." },
};

export function EvidenceBadge({ level }: { level: EvidenceLevel | null | undefined }) {
  if (!level) return null;
  const e = EVIDENCE[level];
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Badge variant="outline" className={cn("cursor-help gap-1 font-normal", e.cls)}>
          {level === "insufficient" ? <CircleDashed className="size-3" /> : <ShieldAlert className="size-3" />}
          {level[0].toUpperCase() + level.slice(1)} evidence
        </Badge>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs">{e.text} Computed from reranker relevance and citation validation, not LLM self-assessment.</TooltipContent>
    </Tooltip>
  );
}

export function ConfirmAction({
  trigger, title, description, confirmLabel = "Delete", onConfirm, destructive = true,
}: {
  trigger: ReactNode; title: string; description: ReactNode; confirmLabel?: string; onConfirm: () => Promise<unknown> | void; destructive?: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  return (
    <AlertDialog open={open} onOpenChange={setOpen}>
      <AlertDialogTrigger asChild>{trigger}</AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>{description}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            disabled={busy}
            className={destructive ? "bg-destructive text-white hover:bg-destructive/90" : undefined}
            onClick={async (e) => {
              e.preventDefault();
              setBusy(true);
              try {
                await onConfirm();
                setOpen(false);
              } catch (err) {
                toast.error(errorMessage(err));
              } finally {
                setBusy(false);
              }
            }}
          >
            {busy && <Loader2 className="size-4 animate-spin" />}
            {confirmLabel}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

export function StatCard({ label, value, hint, icon }: { label: string; value: ReactNode; hint?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="rounded-xl border bg-card p-4">
      <div className="flex items-center justify-between text-xs font-medium text-muted-foreground">
        {label}
        {icon}
      </div>
      <div className="mt-1.5 text-2xl font-semibold tabular-nums">{value}</div>
      {hint && <div className="mt-0.5 text-xs text-muted-foreground">{hint}</div>}
    </div>
  );
}

export function useKnowledgeBases(status?: "active" | "archived") {
  const ws = useWorkspaceId();
  return useQuery({
    queryKey: ["kbs", ws, status],
    queryFn: () => api<KnowledgeBase[]>("/knowledge-bases", { query: { workspace_id: ws, status } }),
    enabled: !!ws,
  });
}

export function useAllDocuments(kbIds?: string[]) {
  const ws = useWorkspaceId();
  return useQuery({
    queryKey: ["docs-all", ws, kbIds],
    queryFn: async () => {
      const r = await api<Paged<DocumentItem>>("/documents", { query: { workspace_id: ws, page_size: 100, status: "completed" } });
      return kbIds?.length ? r.items.filter((d) => kbIds.includes(d.knowledge_base_id)) : r.items;
    },
    enabled: !!ws,
  });
}

/** Multi-select popover used for knowledge bases and documents. */
export function MultiPicker<T extends { id: string }>({
  label, items, selected, onChange, render, emptyText, max,
}: {
  label: string; items: T[]; selected: string[]; onChange: (ids: string[]) => void; render: (t: T) => ReactNode; emptyText: string; max?: number;
}) {
  const [q, setQ] = useState("");
  const filtered = items.filter((i) => !q || String(render(i)).toLowerCase().includes(q.toLowerCase()) || JSON.stringify(i).toLowerCase().includes(q.toLowerCase()));
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="outline" size="sm" className="max-w-full justify-start font-normal">
          <span className="truncate">{selected.length ? `${label}: ${selected.length} selected` : `${label}: all`}</span>
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-80 p-2" align="start">
        <input
          aria-label={`Filter ${label}`}
          className="mb-2 h-8 w-full rounded-md border bg-transparent px-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/40"
          placeholder="Filter…"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <ScrollArea className="max-h-64">
          {filtered.length === 0 && <p className="p-2 text-sm text-muted-foreground">{emptyText}</p>}
          {filtered.map((i) => {
            const checked = selected.includes(i.id);
            const disabled = !checked && max !== undefined && selected.length >= max;
            return (
              <label key={i.id} className={cn("flex cursor-pointer items-start gap-2 rounded-md p-1.5 text-sm hover:bg-muted", disabled && "opacity-50")}>
                <Checkbox
                  checked={checked}
                  disabled={disabled}
                  onCheckedChange={(v) => onChange(v ? [...selected, i.id] : selected.filter((s) => s !== i.id))}
                  className="mt-0.5"
                />
                <span className="min-w-0 flex-1">{render(i)}</span>
              </label>
            );
          })}
        </ScrollArea>
        {selected.length > 0 && (
          <Button variant="ghost" size="sm" className="mt-1 w-full" onClick={() => onChange([])}>
            Clear selection
          </Button>
        )}
      </PopoverContent>
    </Popover>
  );
}

export function ScopePicker({
  kbIds, docIds, onKbIds, onDocIds, maxDocs, hideKb,
}: { kbIds: string[]; docIds: string[]; onKbIds: (v: string[]) => void; onDocIds?: (v: string[]) => void; maxDocs?: number; hideKb?: boolean }) {
  const kbs = useKnowledgeBases("active");
  const docs = useAllDocuments(kbIds);
  return (
    <div className="flex flex-wrap gap-2">
      {!hideKb && <MultiPicker
        label="Knowledge bases"
        items={kbs.data ?? []}
        selected={kbIds}
        onChange={onKbIds}
        render={(k) => <span className="block truncate">{k.name}</span>}
        emptyText="No knowledge bases yet"
      />}
      {onDocIds && (
        <MultiPicker
          label="Documents"
          items={docs.data ?? []}
          selected={docIds}
          onChange={onDocIds}
          max={maxDocs}
          render={(d) => (
            <span className="block min-w-0">
              <span className="block truncate">{d.title}</span>
              <span className="block truncate text-xs text-muted-foreground">{d.file_name}</span>
            </span>
          )}
          emptyText="No processed documents"
        />
      )}
    </div>
  );
}

export function Field({ label, htmlFor, error, hint, children }: { label: string; htmlFor?: string; error?: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <div className="space-y-1.5">
      <label htmlFor={htmlFor} className="text-sm font-medium">
        {label}
      </label>
      {children}
      {hint && !error && <p className="text-xs text-muted-foreground">{hint}</p>}
      {error && (
        <p role="alert" className="text-xs text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}

export function DisabledHint({ reason, children }: { reason: string; children: ReactNode }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span tabIndex={0}>{children}</span>
      </TooltipTrigger>
      <TooltipContent>{reason}</TooltipContent>
    </Tooltip>
  );
}
