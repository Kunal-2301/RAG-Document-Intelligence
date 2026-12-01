"use client";

import Link from "next/link";
import ReactMarkdown from "react-markdown";
import rehypeSanitize, { defaultSchema } from "rehype-sanitize";
import remarkGfm from "remark-gfm";
import { AlertTriangle, CheckCircle2, ExternalLink, FileText, XCircle } from "lucide-react";
import type { ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { cn } from "@/lib/utils";

// Sanitisation: default GitHub schema, plus <details>/<summary>; images are never rendered (exfiltration guard).
const schema = {
  ...defaultSchema,
  tagNames: [...(defaultSchema.tagNames ?? []).filter((t) => t !== "img"), "details", "summary"],
};

/** Turn [S12] / [S1][S3] markers into in-page citation links outside code spans. */
function linkCitations(md: string): string {
  return md
    .split(/(```[\s\S]*?```|`[^`]*`)/g)
    .map((part, i) => (i % 2 === 1 ? part : part.replace(/\[S(\d{1,3})\]/g, "[S$1](#cite-$1)")))
    .join("");
}

export function Markdown({
  content, onCite, citations, className,
}: { content: string; onCite?: (marker: number) => void; citations?: { marker: number; valid?: boolean }[]; className?: string }) {
  const valid = new Map((citations ?? []).map((c) => [c.marker, c.valid !== false]));
  return (
    <div className={cn("prose-dm break-words", className)}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[[rehypeSanitize, schema]]}
        components={{
          a({ href, children }) {
            const m = href?.match(/^#cite-(\d+)$/);
            if (m) {
              const n = Number(m[1]);
              const ok = valid.get(n);
              return (
                <button
                  type="button"
                  onClick={() => onCite?.(n)}
                  aria-label={`Open source ${n}`}
                  className={cn(
                    "mx-0.5 inline-flex h-[1.15rem] items-center rounded-[5px] border px-1 align-[1px] text-[0.68rem] font-semibold tabular-nums no-underline transition-colors",
                    ok === false
                      ? "border-destructive/40 bg-destructive/10 text-destructive hover:bg-destructive/20"
                      : "border-primary/25 bg-primary/8 text-primary hover:bg-primary/15",
                  )}
                  title={ok === false ? "Citation could not be validated against its source" : undefined}
                >
                  S{n}
                </button>
              );
            }
            const external = href?.startsWith("http");
            return (
              <a href={href} target={external ? "_blank" : undefined} rel={external ? "noopener noreferrer nofollow" : undefined}>
                {children}
              </a>
            );
          },
        }}
      >
        {linkCitations(content)}
      </ReactMarkdown>
    </div>
  );
}

export interface CitationLike {
  marker: number;
  document_id: string | null;
  chunk_id?: string | null;
  document_title: string;
  file_name: string;
  page: number | null;
  section: string | null;
  excerpt: string;
  highlight?: string;
  valid?: boolean;
  support_score?: number | null;
  relevance?: number | null;
  location?: string;
  injection_flags?: string[];
  used_in_answer?: boolean;
}

export function viewerHref(c: { document_id: string | null; chunk_id?: string | null; page: number | null }) {
  if (!c.document_id) return null;
  const q = new URLSearchParams();
  if (c.page) q.set("page", String(c.page));
  if (c.chunk_id) q.set("chunk", c.chunk_id);
  return `/documents/${c.document_id}${q.size ? `?${q}` : ""}`;
}

function Highlighted({ text, highlight }: { text: string; highlight?: string }) {
  if (!highlight) return <>{text}</>;
  const i = text.indexOf(highlight.slice(0, 120));
  if (i < 0) return <>{text}</>;
  const end = i + highlight.length;
  return (
    <>
      {text.slice(0, i)}
      <mark className="hl">{text.slice(i, end)}</mark>
      {text.slice(end)}
    </>
  );
}

export function CitationSheet({ citation, onClose }: { citation: CitationLike | null; onClose: () => void }) {
  const href = citation ? viewerHref(citation) : null;
  return (
    <Sheet open={!!citation} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-lg">
        {citation && (
          <>
            <SheetHeader>
              <SheetTitle className="flex items-center gap-2">
                <Badge variant="outline" className="tabular-nums">S{citation.marker}</Badge>
                <span className="truncate">{citation.document_title}</span>
              </SheetTitle>
              <SheetDescription>
                {citation.file_name}
                {citation.location ? ` · ${citation.location}` : citation.page ? ` · page ${citation.page}` : ""}
              </SheetDescription>
            </SheetHeader>
            <div className="space-y-4 px-4 pb-6">
              <div className="flex flex-wrap gap-2 text-xs">
                {citation.valid === false ? (
                  <Badge variant="outline" className="gap-1 border-destructive/30 bg-destructive/10 text-destructive"><XCircle className="size-3" />Not validated</Badge>
                ) : citation.used_in_answer !== false && citation.support_score != null ? (
                  <Badge variant="outline" className="gap-1 border-success/30 bg-success/10 text-success"><CheckCircle2 className="size-3" />Validated</Badge>
                ) : null}
                {citation.support_score != null && <Badge variant="secondary">support {citation.support_score.toFixed(2)}</Badge>}
                {citation.relevance != null && <Badge variant="secondary">relevance {citation.relevance.toFixed(2)}</Badge>}
                {citation.used_in_answer === false && <Badge variant="secondary">retrieved, not cited</Badge>}
              </div>
              {citation.injection_flags && citation.injection_flags.length > 0 && (
                <div className="flex gap-2 rounded-lg border border-warning/40 bg-warning/10 p-3 text-xs">
                  <AlertTriangle className="size-4 shrink-0 text-[oklch(0.55_0.13_70)]" />
                  <span>This passage contains text resembling instructions ({citation.injection_flags.join(", ")}). It was treated as untrusted data and never followed.</span>
                </div>
              )}
              {citation.section && <p className="text-xs text-muted-foreground">Section: {citation.section}</p>}
              <blockquote className="whitespace-pre-wrap rounded-lg border bg-muted/40 p-3 text-sm leading-relaxed">
                <Highlighted text={citation.excerpt} highlight={citation.highlight} />
              </blockquote>
              {href ? (
                <Button asChild className="w-full">
                  <Link href={href}>
                    <FileText className="size-4" /> Open in document viewer <ExternalLink className="size-3.5" />
                  </Link>
                </Button>
              ) : (
                <p className="text-xs text-muted-foreground">The source document has been deleted.</p>
              )}
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}

export function SourceList({
  sources, onOpen, title = "Sources", empty,
}: { sources: CitationLike[]; onOpen: (c: CitationLike) => void; title?: string; empty?: ReactNode }) {
  if (!sources.length) return <>{empty ?? null}</>;
  return (
    <div className="space-y-2">
      <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{title}</p>
      {sources.map((s) => (
        <button
          key={`${s.marker}-${s.chunk_id}`}
          type="button"
          onClick={() => onOpen(s)}
          className={cn(
            "w-full rounded-lg border bg-card p-2.5 text-left text-sm transition-colors hover:border-primary/40 hover:bg-accent/40",
            s.used_in_answer === false && "opacity-70",
          )}
        >
          <div className="flex items-center gap-2">
            <Badge variant="outline" className={cn("tabular-nums", s.valid === false && "border-destructive/40 text-destructive")}>S{s.marker}</Badge>
            <span className="truncate font-medium">{s.document_title}</span>
            {s.injection_flags && s.injection_flags.length > 0 && <AlertTriangle className="size-3.5 shrink-0 text-[oklch(0.55_0.13_70)]" aria-label="Contains instruction-like text" />}
          </div>
          <p className="mt-1 text-xs text-muted-foreground">{s.location || (s.page ? `page ${s.page}` : s.file_name)}</p>
          <p className="mt-1 line-clamp-2 text-xs text-muted-foreground">{s.highlight || s.excerpt}</p>
        </button>
      ))}
    </div>
  );
}
