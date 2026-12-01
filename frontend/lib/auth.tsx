"use client";

import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { api, refreshAccessToken, setAccessToken } from "@/lib/api";
import type { User, Workspace } from "@/types/api";

type Status = "loading" | "authenticated" | "anonymous";

interface AuthCtx {
  status: Status;
  user: User | null;
  workspaces: Workspace[];
  workspace: Workspace | null;
  workspaceId: string | null;
  setWorkspaceId: (id: string) => void;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, password: string, fullName: string) => Promise<void>;
  logout: () => Promise<void>;
  reload: () => Promise<void>;
  canWrite: boolean;
  canManage: boolean;
}

const Ctx = createContext<AuthCtx | null>(null);
const WS_KEY = "documind.workspace";

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const [status, setStatus] = useState<Status>("loading");
  const [user, setUser] = useState<User | null>(null);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [workspaceId, setWsId] = useState<string | null>(null);

  const loadSession = useCallback(async () => {
    const [me, ws] = await Promise.all([api<User>("/auth/me"), api<Workspace[]>("/workspaces")]);
    setUser(me);
    setWorkspaces(ws);
    let stored: string | null = null;
    try {
      stored = localStorage.getItem(WS_KEY);
    } catch {
      /* storage unavailable */
    }
    setWsId(ws.find((w) => w.id === stored)?.id ?? ws[0]?.id ?? null);
    setStatus("authenticated");
  }, []);

  useEffect(() => {
    let alive = true;
    (async () => {
      const token = await refreshAccessToken();
      if (!alive) return;
      if (!token) {
        setStatus("anonymous");
        return;
      }
      try {
        await loadSession();
      } catch {
        if (alive) setStatus("anonymous");
      }
    })();
    return () => {
      alive = false;
    };
  }, [loadSession]);

  const setWorkspaceId = useCallback(
    (id: string) => {
      setWsId(id);
      try {
        localStorage.setItem(WS_KEY, id);
      } catch {
        /* ignore */
      }
      qc.clear();
    },
    [qc],
  );

  const login = useCallback(
    async (email: string, password: string) => {
      const t = await api<{ access_token: string; expires_in: number }>("/auth/login", { json: { email, password } });
      setAccessToken(t.access_token, t.expires_in);
      await loadSession();
    },
    [loadSession],
  );

  const register = useCallback(
    async (email: string, password: string, fullName: string) => {
      const t = await api<{ access_token: string; expires_in: number }>("/auth/register", {
        json: { email, password, full_name: fullName },
      });
      setAccessToken(t.access_token, t.expires_in);
      await loadSession();
    },
    [loadSession],
  );

  const logout = useCallback(async () => {
    try {
      await api("/auth/logout", { method: "POST" });
    } finally {
      setAccessToken(null);
      setUser(null);
      setWorkspaces([]);
      setStatus("anonymous");
      qc.clear();
    }
  }, [qc]);

  const value = useMemo<AuthCtx>(() => {
    const workspace = workspaces.find((w) => w.id === workspaceId) ?? null;
    const role = workspace?.role;
    return {
      status, user, workspaces, workspace, workspaceId, setWorkspaceId, login, register, logout,
      reload: loadSession,
      canWrite: role === "owner" || role === "admin" || role === "member",
      canManage: role === "owner" || role === "admin",
    };
  }, [status, user, workspaces, workspaceId, setWorkspaceId, login, register, logout, loadSession]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth() {
  const c = useContext(Ctx);
  if (!c) throw new Error("useAuth must be used inside AuthProvider");
  return c;
}

/** Workspace id for queries; pages only render inside the authenticated shell, so it is set. */
export function useWorkspaceId(): string {
  return useAuth().workspaceId ?? "";
}
