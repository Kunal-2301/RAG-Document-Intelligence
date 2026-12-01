"use client";

import { Loader2 } from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import { AppShell } from "@/components/app-shell";
import { useAuth } from "@/lib/auth";

export function FullPageLoader({ label = "Loading your workspace…" }: { label?: string }) {
  return (
    <div className="flex min-h-screen items-center justify-center text-muted-foreground" aria-busy="true">
      <Loader2 className="mr-2 size-5 animate-spin" /> {label}
    </div>
  );
}

/** Client-side auth guard for the authenticated area (tokens live in memory, so this cannot run on the server). */
export function AppGate({ children }: { children: ReactNode }) {
  const { status, workspaceId } = useAuth();
  const router = useRouter();
  const path = usePathname();

  useEffect(() => {
    if (status === "anonymous") router.replace(`/login?next=${encodeURIComponent(path)}`);
  }, [status, router, path]);

  if (status !== "authenticated" || !workspaceId) return <FullPageLoader />;
  return <AppShell>{children}</AppShell>;
}
