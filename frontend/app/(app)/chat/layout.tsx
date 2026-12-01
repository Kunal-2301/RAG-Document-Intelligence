"use client";

import { useQuery } from "@tanstack/react-query";
import { MessageSquarePlus, Search } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { useWorkspaceId } from "@/lib/auth";
import { relative } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { Conversation, Paged } from "@/types/api";

export default function ChatLayout({ children }: { children: ReactNode }) {
  const ws = useWorkspaceId();
  const params = useParams<{ id?: string }>();
  const [q, setQ] = useState("");
  const convs = useQuery({ queryKey: ["conversations", ws, q], queryFn: () => api<Paged<Conversation>>("/chat/conversations", { query: { workspace_id: ws, q, page_size: 50 } }) });
  return (
    <div className="flex min-h-0 flex-1">
      <aside className={cn("w-72 shrink-0 flex-col border-r bg-card/50", params.id ? "hidden xl:flex" : "hidden md:flex")} aria-label="Conversation history">
        <div className="space-y-2 border-b p-3">
          <Button asChild className="w-full"><Link href="/chat"><MessageSquarePlus className="size-4" /> New conversation</Link></Button>
          <div className="relative">
            <Search className="pointer-events-none absolute left-2 top-2 size-4 text-muted-foreground" />
            <Input aria-label="Search conversations" className="h-8 pl-7" placeholder="Search history…" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
        </div>
        <nav className="flex-1 overflow-y-auto p-2">
          {convs.isPending ? <div className="space-y-2">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-10" />)}</div> : convs.data?.items.length === 0 ? (
            <p className="p-3 text-sm text-muted-foreground">No conversations{q ? " match" : " yet"}.</p>
          ) : (
            <ul className="space-y-0.5">
              {convs.data?.items.map((c) => (
                <li key={c.id}>
                  <Link href={`/chat/${c.id}`} className={cn("block rounded-md px-2.5 py-2 text-sm hover:bg-muted", params.id === c.id && "bg-muted font-medium")}>
                    <span className="block truncate">{c.title}</span>
                    <span className="text-xs text-muted-foreground">{c.message_count} msgs · {relative(c.updated_at)}</span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </nav>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">{children}</div>
    </div>
  );
}
