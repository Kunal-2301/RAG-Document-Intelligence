"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle, ArrowLeft, Check, Copy, Download, FileSearch, Loader2, MoreHorizontal, Pencil, Send, Square, Trash2, Eraser,
} from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { ConfirmAction, ErrorState, EvidenceBadge, LoadingRows, ScopePicker, useKnowledgeBases } from "@/components/common";
import { CitationSheet, Markdown, SourceList, type CitationLike } from "@/components/markdown";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { api, download, streamSSE } from "@/lib/api";
import { errorMessage, ms } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { AnswerStyle, Citation, Conversation, Message } from "@/types/api";

const STAGES: Record<string, string> = { retrieving: "Searching documents…", generating: "Writing answer…", validating: "Validating citations…" };

function AssistantMessage({ m, onCite, onSources, active }: { m: Message; onCite: (c: CitationLike) => void; onSources: () => void; active: boolean }) {
  const [copied, setCopied] = useState(false);
  const used = m.citations.filter((c) => c.used_in_answer);
  const ver = m.evidence_details?.verification;
  const val = m.evidence_details?.validation;
  const open = (n: number) => { const c = m.citations.find((x) => x.marker === n); if (c) onCite(c as CitationLike); };
  return (
    <div className={cn("rounded-xl border bg-card p-4", active && "ring-1 ring-primary/30")}>
      {m.content ? <Markdown content={m.content} onCite={open} citations={m.citations} /> : m.status === "streaming" ? null : <p className="text-sm text-muted-foreground">(empty)</p>}
      {m.status === "cancelled" && <p className="mt-2 text-xs text-muted-foreground">Generation was stopped.</p>}
      {m.status === "failed" && <p className="mt-2 text-xs text-destructive">The answer could not be completed.</p>}
      {m.status === "completed" && (
        <div className="mt-3 flex flex-wrap items-center gap-2 border-t pt-3 text-xs text-muted-foreground">
          <EvidenceBadge level={m.evidence_quality} />
          <Badge variant="secondary" className="font-normal">{m.generation_mode === "llm" ? m.model : "extractive · no LLM"}</Badge>
          {m.usage?.total_ms != null && <span className="tabular-nums">{ms(m.usage.total_ms)}</span>}
          {used.length > 0 && <button type="button" onClick={onSources} className="underline-offset-2 hover:underline">{used.length} source{used.length > 1 ? "s" : ""}</button>}
          <span className="ml-auto flex items-center gap-1">
            {m.retrieval_execution_id && <Button asChild variant="ghost" size="xs"><Link href={`/inspector/${m.retrieval_execution_id}`}><FileSearch className="size-3.5" /> Inspect</Link></Button>}
            <Button variant="ghost" size="xs" aria-label="Copy answer" onClick={() => { navigator.clipboard.writeText(m.content); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>{copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}</Button>
          </span>
        </div>
      )}
      {m.status === "completed" && (val?.invalid_markers?.length > 0 || (ver && ver.recommendation !== "accept") || m.evidence_details?.notice) && (
        <div className="mt-2 space-y-1 rounded-md border border-warning/40 bg-warning/10 p-2 text-xs">
          {m.evidence_details?.notice && <p>{m.evidence_details.notice}</p>}
          {val?.invalid_markers?.length > 0 && <p><AlertTriangle className="mr-1 inline size-3.5" />Removed citations to sources that were not retrieved: {val.invalid_markers.map((x: number) => `S${x}`).join(", ")}.</p>}
          {ver && ver.recommendation !== "accept" && <p>Verification: <strong>{ver.recommendation}</strong>{ver.reasons?.length ? ` — ${ver.reasons.join("; ")}` : ""}</p>}
          {val?.unsupported_sentences?.length > 0 && <p>Possibly unsupported: “{val.unsupported_sentences[0]}”</p>}
        </div>
      )}
    </div>
  );
}

export default function ConversationPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const qc = useQueryClient();
  const kbs = useKnowledgeBases();
  const conv = useQuery({ queryKey: ["conversation", id], queryFn: () => api<Conversation & { messages: Message[] }>(`/chat/conversations/${id}`) });
  // Server messages are the source of truth; `live` overlays them only while a turn is streaming.
  const [live, setLive] = useState<Message[] | null>(null);
  const [input, setInput] = useState("");
  const [stage, setStage] = useState<string | null>(null);
  const [streaming, setStreaming] = useState(false);
  const [cite, setCite] = useState<CitationLike | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [renaming, setRenaming] = useState(false);
  const [title, setTitle] = useState("");
  const [scopeOpen, setScopeOpen] = useState(false);
  const [scopeKb, setScopeKb] = useState<string[]>([]);
  const [scopeDocs, setScopeDocs] = useState<string[]>([]);
  const abort = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const sentPending = useRef(false);

  const messages = live ?? conv.data?.messages ?? [];
  const lastLen = messages[messages.length - 1]?.content.length ?? 0;
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [messages.length, lastLen]);

  const patch = useMutation({
    mutationFn: (body: Partial<Conversation>) => api<Conversation>(`/chat/conversations/${id}`, { method: "PATCH", json: body }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["conversation", id] }); qc.invalidateQueries({ queryKey: ["conversations"] }); },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const send = async (text: string) => {
    const q = text.trim();
    if (!q || streaming) return;
    setInput("");
    const now = new Date().toISOString();
    const userMsg: Message = { id: `tmp-u-${now}`, role: "user", content: q, status: "completed", evidence_quality: null, evidence_details: {}, generation_mode: null, model: null, retrieval_execution_id: null, usage: {}, created_at: now, citations: [] };
    const asst: Message = { ...userMsg, id: `tmp-a-${now}`, role: "assistant", content: "", status: "streaming" };
    setLive([...messages, userMsg, asst]);
    setStreaming(true);
    setStage("retrieving");
    abort.current = new AbortController();
    const update = (fn: (a: Message) => Message) => setLive((ms_) => (ms_ ?? []).map((m) => (m.id === asst.id ? fn(m) : m)));
    try {
      await streamSSE(`/chat/conversations/${id}/messages`, { content: q }, (ev) => {
        if (ev.event === "status") setStage(ev.data.stage);
        else if (ev.event === "retrieval") update((a) => ({ ...a, citations: ev.data.sources.map((s: Citation) => ({ ...s, used_in_answer: false })) }));
        else if (ev.event === "token") update((a) => ({ ...a, content: a.content + ev.data.text }));
        else if (ev.event === "reset") update((a) => ({ ...a, content: "" }));
        else if (ev.event === "done") { update(() => ev.data as Message); setSelected(ev.data.id); }
        else if (ev.event === "error") { update((a) => ({ ...a, status: "failed" })); toast.error(ev.data.message); }
      }, abort.current.signal);
    } catch (e) {
      if ((e as Error).name === "AbortError") update((a) => ({ ...a, status: "cancelled" }));
      else { update((a) => ({ ...a, status: "failed" })); toast.error(errorMessage(e)); }
    } finally {
      setStreaming(false);
      setStage(null);
      abort.current = null;
      qc.invalidateQueries({ queryKey: ["conversations"] });
      // Wait for the persisted version (with server ids/citations) before dropping the live overlay.
      await new Promise((r) => setTimeout(r, 300));
      await qc.invalidateQueries({ queryKey: ["conversation", id] });
      setLive(null);
    }
  };

  useEffect(() => {
    if (sentPending.current || !conv.data) return;
    const key = `documind.pending.${id}`;
    const pending = sessionStorage.getItem(key);
    if (pending) { sentPending.current = true; sessionStorage.removeItem(key); setTimeout(() => void send(pending), 0); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [conv.data, id]);

  if (conv.isError) return <div className="p-6"><ErrorState error={conv.error} onRetry={() => conv.refetch()} /></div>;
  if (conv.isPending) return <div className="p-6"><LoadingRows rows={6} /></div>;
  const c = conv.data;
  const assistantMsgs = messages.filter((m) => m.role === "assistant");
  const focus = assistantMsgs.find((m) => m.id === selected) ?? assistantMsgs[assistantMsgs.length - 1];
  const kbNames = (kbs.data ?? []).filter((k) => c.knowledge_base_ids.includes(k.id)).map((k) => k.name);

  return (
    <div className="flex min-h-0 flex-1">
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex flex-wrap items-center gap-2 border-b px-4 py-2.5">
          <Button asChild variant="ghost" size="icon-sm" className="xl:hidden" aria-label="All conversations"><Link href="/chat"><ArrowLeft className="size-4" /></Link></Button>
          <h1 className="min-w-0 flex-1 truncate font-medium">{c.title}</h1>
          <button type="button" onClick={() => { setScopeKb(c.knowledge_base_ids); setScopeDocs(c.document_ids); setScopeOpen(true); }} className="hidden max-w-xs truncate rounded-md border px-2 py-1 text-xs text-muted-foreground hover:bg-muted sm:block" title="Change scope">
            {c.document_ids.length ? `${c.document_ids.length} document(s)` : kbNames.join(", ") || "All knowledge bases"}
          </button>
          <Select value={c.answer_style} onValueChange={(v) => patch.mutate({ answer_style: v as AnswerStyle })}>
            <SelectTrigger size="sm" className="w-32" aria-label="Answer style"><SelectValue /></SelectTrigger>
            <SelectContent>{["concise", "detailed", "executive", "technical", "academic", "bullets", "json"].map((s) => <SelectItem key={s} value={s} className="capitalize">{s}</SelectItem>)}</SelectContent>
          </Select>
          <DropdownMenu>
            <DropdownMenuTrigger asChild><Button variant="ghost" size="icon-sm" aria-label="Conversation actions"><MoreHorizontal className="size-4" /></Button></DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onSelect={() => { setTitle(c.title); setRenaming(true); }}><Pencil className="size-4" /> Rename</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => { setScopeKb(c.knowledge_base_ids); setScopeDocs(c.document_ids); setScopeOpen(true); }}>Change documents</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => download(`/chat/conversations/${id}/export`, { format: "md" })}><Download className="size-4" /> Export Markdown</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => download(`/chat/conversations/${id}/export`, { format: "json" })}><Download className="size-4" /> Export JSON</DropdownMenuItem>
              <DropdownMenuSeparator />
              <ConfirmAction trigger={<DropdownMenuItem onSelect={(e) => e.preventDefault()}><Eraser className="size-4" /> Clear messages</DropdownMenuItem>} title="Clear this conversation?" description="All messages are deleted; the conversation and its scope remain." confirmLabel="Clear"
                onConfirm={async () => { await api(`/chat/conversations/${id}/clear`, { method: "POST" }); setLive(null); await qc.invalidateQueries({ queryKey: ["conversation", id] }); }} />
              <ConfirmAction trigger={<DropdownMenuItem onSelect={(e) => e.preventDefault()} className="text-destructive"><Trash2 className="size-4" /> Delete</DropdownMenuItem>} title="Delete this conversation?" description="This cannot be undone."
                onConfirm={async () => { await api(`/chat/conversations/${id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["conversations"] }); router.replace("/chat"); }} />
            </DropdownMenuContent>
          </DropdownMenu>
        </header>

        <div className="flex-1 overflow-y-auto px-4 py-5">
          <div className="mx-auto max-w-3xl space-y-4" aria-live="polite">
            {messages.length === 0 && <p className="py-16 text-center text-sm text-muted-foreground">Ask a question to begin. Answers cite their sources.</p>}
            {messages.map((m) => m.role === "user" ? (
              <div key={m.id} className="flex justify-end"><div className="max-w-[85%] whitespace-pre-wrap rounded-xl bg-primary px-4 py-2.5 text-sm text-primary-foreground">{m.content}</div></div>
            ) : (
              <div key={m.id} onClick={() => setSelected(m.id)}>
                <AssistantMessage m={m} active={focus?.id === m.id && assistantMsgs.length > 1} onCite={setCite} onSources={() => setSelected(m.id)} />
              </div>
            ))}
            {streaming && stage && <p className="flex items-center gap-2 text-xs text-muted-foreground"><Loader2 className="size-3.5 animate-spin" /> {STAGES[stage] ?? stage}</p>}
            <div ref={bottom} />
          </div>
        </div>

        <form className="border-t bg-background p-3" onSubmit={(e) => { e.preventDefault(); void send(input); }}>
          <div className="mx-auto flex max-w-3xl items-end gap-2">
            <Textarea aria-label="Message" rows={2} className="max-h-48 min-h-[2.75rem] resize-none" placeholder="Ask a follow-up…" value={input} onChange={(e) => setInput(e.target.value)} maxLength={8000}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void send(input); } }} />
            {streaming ? (
              <Button type="button" variant="outline" onClick={() => abort.current?.abort()} aria-label="Stop generating"><Square className="size-4" /> Stop</Button>
            ) : (
              <Button type="submit" disabled={!input.trim()} aria-label="Send"><Send className="size-4" /></Button>
            )}
          </div>
        </form>
      </div>

      <aside className="hidden w-80 shrink-0 overflow-y-auto border-l bg-card/40 p-4 lg:block" aria-label="Sources">
        {focus ? (
          <SourceList
            sources={[...focus.citations].sort((a, b) => Number(b.used_in_answer) - Number(a.used_in_answer) || a.marker - b.marker) as CitationLike[]}
            onOpen={setCite}
            title={streaming && focus.status === "streaming" ? "Retrieved sources" : "Sources for this answer"}
            empty={<p className="text-sm text-muted-foreground">No sources were retrieved for this answer.</p>}
          />
        ) : <p className="text-sm text-muted-foreground">Sources for each answer appear here. Click a citation chip to see the exact passage.</p>}
      </aside>

      <CitationSheet citation={cite} onClose={() => setCite(null)} />
      <Dialog open={renaming} onOpenChange={setRenaming}>
        <DialogContent>
          <DialogHeader><DialogTitle>Rename conversation</DialogTitle></DialogHeader>
          <Input aria-label="Title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} />
          <DialogFooter><Button disabled={!title.trim()} onClick={() => { patch.mutate({ title }); setRenaming(false); }}>Save</Button></DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog open={scopeOpen} onOpenChange={setScopeOpen}>
        <DialogContent>
          <DialogHeader><DialogTitle>Documents for this conversation</DialogTitle></DialogHeader>
          <p className="text-sm text-muted-foreground">Leave empty to search all active knowledge bases.</p>
          <ScopePicker kbIds={scopeKb} docIds={scopeDocs} onKbIds={setScopeKb} onDocIds={setScopeDocs} />
          <DialogFooter><Button onClick={() => { patch.mutate({ knowledge_base_ids: scopeKb, document_ids: scopeDocs }); setScopeOpen(false); }}>Save</Button></DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
