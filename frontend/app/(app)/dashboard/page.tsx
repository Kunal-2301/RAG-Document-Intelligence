"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, FileStack, FlaskConical, Library, Loader2, MessagesSquare, Search, Sparkles, Upload } from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";

import { EmptyState, ErrorState, LoadingRows, PageHeader, StatCard, StatusBadge } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { api } from "@/lib/api";
import { useAuth, useWorkspaceId } from "@/lib/auth";
import { errorMessage, relative } from "@/lib/format";

interface Dash {
  counts: Record<string, number>;
  recent_documents: { id: string; title: string; file_type: string; status: string; created_at: string; knowledge_base: string }[];
  recent_conversations: { id: string; title: string; updated_at: string; messages: number }[];
}

const ACTIONS = [
  { href: "/documents?upload=1", label: "Upload documents", icon: Upload },
  { href: "/chat", label: "Ask a question", icon: MessagesSquare },
  { href: "/search", label: "Search", icon: Search },
  { href: "/research", label: "Run research", icon: Bot },
  { href: "/intelligence", label: "Summarize & extract", icon: Sparkles },
  { href: "/evaluation", label: "Evaluate retrieval", icon: FlaskConical },
];

export default function DashboardPage() {
  const ws = useWorkspaceId();
  const { user, canWrite } = useAuth();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["dashboard", ws], queryFn: () => api<Dash>("/analytics/dashboard", { query: { workspace_id: ws } }), refetchInterval: (s) => (s.state.data?.counts.processing ? 3000 : false) });
  const demo = useQuery({ queryKey: ["demo", ws], queryFn: () => api<{ enabled: boolean; loaded: boolean }>("/demo/status", { query: { workspace_id: ws } }) });
  const loadDemo = useMutation({
    mutationFn: () => api("/demo/load", { json: { workspace_id: ws } }),
    onSuccess: () => {
      toast.success("Demo documents are being processed. This takes about a minute.");
      qc.invalidateQueries();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const c = q.data?.counts;
  return (
    <div>
      <PageHeader title={`Welcome${user?.full_name ? `, ${user.full_name.split(" ")[0]}` : ""}`} description="Overview of your knowledge bases, documents and recent activity." />
      {q.isError ? (
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <StatCard label="Knowledge bases" value={c?.knowledge_bases ?? "—"} icon={<Library className="size-4" />} />
            <StatCard label="Documents" value={c?.documents ?? "—"} hint={c ? `${c.processing} processing · ${c.failed} failed` : undefined} icon={<FileStack className="size-4" />} />
            <StatCard label="Indexed chunks" value={c?.chunks?.toLocaleString() ?? "—"} />
            <StatCard label="Conversations" value={c?.conversations ?? "—"} hint={c ? `${c.reports} reports · ${c.evaluation_runs} eval runs` : undefined} />
          </div>

          {demo.data?.enabled && !demo.data.loaded && c && c.documents === 0 && canWrite && (
            <div className="mt-6 flex flex-col gap-3 rounded-xl border border-primary/20 bg-accent/50 p-4 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <p className="font-medium">New here? Load the demo knowledge base</p>
                <p className="text-sm text-muted-foreground">11 fictional documents (annual report, contracts, policies, slides, spreadsheets), an evaluation dataset and preset configurations. Removable any time.</p>
              </div>
              <Button onClick={() => loadDemo.mutate()} disabled={loadDemo.isPending}>
                {loadDemo.isPending && <Loader2 className="size-4 animate-spin" />} Load demo data
              </Button>
            </div>
          )}

          <div className="mt-6 grid gap-2 sm:grid-cols-3 lg:grid-cols-6">
            {ACTIONS.map((a) => (
              <Link key={a.href} href={a.href} className="flex items-center gap-2 rounded-lg border bg-card px-3 py-2.5 text-sm transition-colors hover:border-primary/40 hover:bg-accent/40">
                <a.icon className="size-4 text-primary" /> {a.label}
              </Link>
            ))}
          </div>

          <div className="mt-6 grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader className="flex-row items-center justify-between">
                <CardTitle className="text-base">Recent documents</CardTitle>
                <Button asChild variant="ghost" size="sm"><Link href="/documents">View all</Link></Button>
              </CardHeader>
              <CardContent>
                {q.isPending ? <LoadingRows rows={4} /> : q.data!.recent_documents.length === 0 ? (
                  <EmptyState title="No documents yet" description="Upload files to a knowledge base to get started." action={<Button asChild size="sm"><Link href="/documents?upload=1">Upload</Link></Button>} />
                ) : (
                  <ul className="divide-y">
                    {q.data!.recent_documents.map((d) => (
                      <li key={d.id} className="flex items-center justify-between gap-3 py-2.5">
                        <Link href={`/documents/${d.id}`} className="min-w-0">
                          <span className="block truncate text-sm font-medium hover:underline">{d.title}</span>
                          <span className="block text-xs text-muted-foreground">{d.knowledge_base} · {d.file_type.toUpperCase()} · {relative(d.created_at)}</span>
                        </Link>
                        <StatusBadge status={d.status} />
                      </li>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="flex-row items-center justify-between">
                <CardTitle className="text-base">Recent conversations</CardTitle>
                <Button asChild variant="ghost" size="sm"><Link href="/chat">Open chat</Link></Button>
              </CardHeader>
              <CardContent>
                {q.isPending ? <LoadingRows rows={4} /> : q.data!.recent_conversations.length === 0 ? (
                  <EmptyState title="No conversations yet" description="Ask a question about your documents." action={<Button asChild size="sm"><Link href="/chat">Start chatting</Link></Button>} />
                ) : (
                  <ul className="divide-y">
                    {q.data!.recent_conversations.map((cv) => (
                      <li key={cv.id} className="py-2.5">
                        <Link href={`/chat/${cv.id}`} className="block">
                          <span className="block truncate text-sm font-medium hover:underline">{cv.title}</span>
                          <span className="block text-xs text-muted-foreground">{cv.messages} messages · {relative(cv.updated_at)}</span>
                        </Link>
                      </li>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
