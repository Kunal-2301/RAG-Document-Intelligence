"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { Loader2, MessagesSquare } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { EmptyState, ScopePicker, useKnowledgeBases } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { useWorkspaceId } from "@/lib/auth";
import { errorMessage } from "@/lib/format";
import type { AnswerStyle, Conversation, Paged } from "@/types/api";

const EXAMPLES = ["Summarize the key risks mentioned across these documents.", "What changed between the two versions of the agreement?", "List all deadlines and who owns them."];

export default function NewChatPage() {
  const ws = useWorkspaceId();
  const router = useRouter();
  const kbs = useKnowledgeBases("active");
  const recent = useQuery({ queryKey: ["conversations", ws, ""], queryFn: () => api<Paged<Conversation>>("/chat/conversations", { query: { workspace_id: ws, page_size: 8 } }) });
  const [kbIds, setKbIds] = useState<string[]>([]);
  const [docIds, setDocIds] = useState<string[]>([]);
  const [style, setStyle] = useState<AnswerStyle>("detailed");
  const [question, setQuestion] = useState("");
  const start = useMutation({
    mutationFn: () => api<Conversation>("/chat/conversations", { json: { workspace_id: ws, knowledge_base_ids: kbIds, document_ids: docIds, answer_style: style } }),
    onSuccess: (c) => {
      if (question.trim()) sessionStorage.setItem(`documind.pending.${c.id}`, question.trim());
      router.push(`/chat/${c.id}`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (kbs.data && kbs.data.length === 0) {
    return <div className="p-6"><EmptyState icon={<MessagesSquare className="size-8" />} title="Nothing to chat with yet" description="Create a knowledge base and upload documents first." action={<Button asChild><Link href="/knowledge-bases">Go to knowledge bases</Link></Button>} /></div>;
  }
  return (
    <div className="flex flex-1 items-start justify-center overflow-y-auto p-4 sm:p-8">
      <div className="w-full max-w-2xl space-y-5 pt-6">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Ask your documents</h1>
          <p className="mt-1 text-sm text-muted-foreground">Choose what to search, then ask. Answers cite the exact passages they rely on.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <ScopePicker kbIds={kbIds} docIds={docIds} onKbIds={setKbIds} onDocIds={setDocIds} />
          <Select value={style} onValueChange={(v) => setStyle(v as AnswerStyle)}>
            <SelectTrigger size="sm" className="w-36" aria-label="Answer style"><SelectValue /></SelectTrigger>
            <SelectContent>{["concise", "detailed", "executive", "technical", "academic", "bullets", "json"].map((s) => <SelectItem key={s} value={s} className="capitalize">{s === "json" ? "Structured JSON" : s}</SelectItem>)}</SelectContent>
          </Select>
        </div>
        <form onSubmit={(e) => { e.preventDefault(); start.mutate(); }} className="space-y-2">
          <Textarea aria-label="Your question" rows={4} placeholder="Ask a question about your documents…" value={question} onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); start.mutate(); } }} />
          <div className="flex justify-between gap-2">
            <p className="text-xs text-muted-foreground">{kbIds.length || docIds.length ? "Scoped search" : "Searching all active knowledge bases"} · Enter to send</p>
            <Button type="submit" disabled={start.isPending}>{start.isPending && <Loader2 className="size-4 animate-spin" />} Start conversation</Button>
          </div>
        </form>
        <div className="flex flex-wrap gap-2">
          {EXAMPLES.map((x) => <button key={x} type="button" onClick={() => setQuestion(x)} className="rounded-full border bg-card px-3 py-1 text-xs text-muted-foreground hover:border-primary/40 hover:text-foreground">{x}</button>)}
        </div>
        {recent.data && recent.data.items.length > 0 && (
          <div className="md:hidden">
            <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Recent</p>
            <ul className="divide-y rounded-lg border bg-card">
              {recent.data.items.map((c) => <li key={c.id}><Link href={`/chat/${c.id}`} className="block truncate px-3 py-2 text-sm">{c.title}</Link></li>)}
            </ul>
          </div>
        )}
      </div>
    </div>
  );
}
