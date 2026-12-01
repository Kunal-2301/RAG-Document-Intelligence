"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { api, eventSource } from "@/lib/api";
import { useWorkspaceId } from "@/lib/auth";

const TERMINAL = new Set(["completed", "failed", "cancelled", "awaiting_approval"]);

/** Subscribe to document processing events (SSE) and refresh document queries when anything changes. */
export function useDocumentEvents() {
  const ws = useWorkspaceId();
  const qc = useQueryClient();
  useEffect(() => {
    if (!ws) return;
    let es: EventSource | null = null;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const connect = () => {
      es = eventSource("/documents/events", { workspace_id: ws });
      es.addEventListener("document", () => {
        if (timer) return;
        timer = setTimeout(() => {
          timer = null;
          qc.invalidateQueries({ queryKey: ["documents"] });
          qc.invalidateQueries({ queryKey: ["document"] });
          qc.invalidateQueries({ queryKey: ["kbs"] });
          qc.invalidateQueries({ queryKey: ["dashboard"] });
        }, 400);
      });
      es.onerror = () => {
        es?.close();
        setTimeout(connect, 5000); // token may have rotated; reconnect with the fresh one
      };
    };
    connect();
    return () => {
      es?.close();
      if (timer) clearTimeout(timer);
    };
  }, [ws, qc]);
}

/** Poll a resource until it reaches a terminal status. */
export function usePolled<T extends { status: string }>(key: unknown[], path: string | null, intervalMs = 1500) {
  return useQuery({
    queryKey: key,
    queryFn: () => api<T>(path!),
    enabled: !!path,
    refetchInterval: (q) => (q.state.data && TERMINAL.has(q.state.data.status) ? false : intervalMs),
  });
}

export const isTerminal = (s?: string) => !!s && TERMINAL.has(s);
