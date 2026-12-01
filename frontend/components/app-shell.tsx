"use client";

import { useQuery } from "@tanstack/react-query";
import {
  BarChart3, BookOpen, Bot, BrainCircuit, ChevronsUpDown, FileSearch, FileStack, FlaskConical, GitCompareArrows,
  LayoutDashboard, Library, LogOut, Menu, MessagesSquare, Microscope, Plus, ScrollText, Search, Settings, Sparkles,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";
import { toast } from "sonner";

import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { errorMessage } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { Capabilities, Workspace } from "@/types/api";

const NAV: { section: string; items: { href: string; label: string; icon: ReactNode }[] }[] = [
  {
    section: "Workspace",
    items: [
      { href: "/dashboard", label: "Dashboard", icon: <LayoutDashboard /> },
      { href: "/knowledge-bases", label: "Knowledge bases", icon: <Library /> },
      { href: "/documents", label: "Documents", icon: <FileStack /> },
      { href: "/chat", label: "Chat", icon: <MessagesSquare /> },
      { href: "/search", label: "Search", icon: <Search /> },
    ],
  },
  {
    section: "Intelligence",
    items: [
      { href: "/research", label: "Research", icon: <Bot /> },
      { href: "/compare", label: "Compare", icon: <GitCompareArrows /> },
      { href: "/intelligence", label: "Analyze & extract", icon: <Sparkles /> },
      { href: "/reports", label: "Reports", icon: <ScrollText /> },
    ],
  },
  {
    section: "Quality",
    items: [
      { href: "/evaluation", label: "Evaluation lab", icon: <FlaskConical /> },
      { href: "/experiments", label: "RAG experiments", icon: <Microscope /> },
      { href: "/inspector", label: "Retrieval inspector", icon: <FileSearch /> },
      { href: "/analytics", label: "Analytics", icon: <BarChart3 /> },
    ],
  },
];

function NavLinks({ onNavigate }: { onNavigate?: () => void }) {
  const path = usePathname();
  return (
    <nav aria-label="Main" className="space-y-5">
      {NAV.map((g) => (
        <div key={g.section}>
          <p className="mb-1 px-2 text-[0.7rem] font-semibold uppercase tracking-wider text-muted-foreground/80">{g.section}</p>
          <ul className="space-y-0.5">
            {g.items.map((i) => {
              const active = path === i.href || path.startsWith(`${i.href}/`);
              return (
                <li key={i.href}>
                  <Link
                    href={i.href}
                    onClick={onNavigate}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "flex items-center gap-2.5 rounded-md px-2 py-1.5 text-sm transition-colors [&_svg]:size-4 [&_svg]:shrink-0",
                      active ? "bg-sidebar-accent font-medium text-sidebar-accent-foreground" : "text-sidebar-foreground/80 hover:bg-sidebar-accent/60",
                    )}
                  >
                    {i.icon}
                    {i.label}
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );
}

function WorkspaceSwitcher() {
  const { workspaces, workspace, setWorkspaceId, reload } = useAuth();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const router = useRouter();
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="outline" className="h-auto w-full justify-between px-2.5 py-2 text-left">
            <span className="min-w-0">
              <span className="block truncate text-sm font-medium">{workspace?.name ?? "Workspace"}</span>
              <span className="block text-xs capitalize text-muted-foreground">{workspace?.role}</span>
            </span>
            <ChevronsUpDown className="size-4 text-muted-foreground" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent className="w-60" align="start">
          <DropdownMenuLabel>Workspaces</DropdownMenuLabel>
          {workspaces.map((w: Workspace) => (
            <DropdownMenuItem
              key={w.id}
              onSelect={() => {
                setWorkspaceId(w.id);
                router.push("/dashboard");
              }}
              className={cn(w.id === workspace?.id && "font-medium")}
            >
              <span className="truncate">{w.name}</span>
              <span className="ml-auto text-xs capitalize text-muted-foreground">{w.role}</span>
            </DropdownMenuItem>
          ))}
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={() => setOpen(true)}>
            <Plus className="size-4" /> New team workspace
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Create workspace</DialogTitle>
            <DialogDescription>Team workspaces can be shared with other DocuMind users.</DialogDescription>
          </DialogHeader>
          <Input aria-label="Workspace name" placeholder="e.g. Legal team" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} />
          <DialogFooter>
            <Button
              disabled={!name.trim() || busy}
              onClick={async () => {
                setBusy(true);
                try {
                  const ws = await api<Workspace>("/workspaces", { json: { name } });
                  await reload();
                  setWorkspaceId(ws.id);
                  setOpen(false);
                  setName("");
                  toast.success("Workspace created");
                } catch (e) {
                  toast.error(errorMessage(e));
                } finally {
                  setBusy(false);
                }
              }}
            >
              Create
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

function UserMenu() {
  const { user, logout } = useAuth();
  const router = useRouter();
  const initials = (user?.full_name || user?.email || "?").split(/\s+/).map((s) => s[0]).join("").slice(0, 2).toUpperCase();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" className="h-auto w-full justify-start gap-2 px-2 py-2">
          <Avatar className="size-7"><AvatarFallback className="text-xs">{initials}</AvatarFallback></Avatar>
          <span className="min-w-0 text-left">
            <span className="block truncate text-sm">{user?.full_name || "Account"}</span>
            <span className="block truncate text-xs text-muted-foreground">{user?.email}</span>
          </span>
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent className="w-56" align="start" side="top">
        <DropdownMenuItem onSelect={() => router.push("/settings")}><Settings className="size-4" /> Settings</DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          onSelect={async () => {
            await logout();
            router.replace("/login");
          }}
        >
          <LogOut className="size-4" /> Sign out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function Brand() {
  return (
    <Link href="/dashboard" className="flex items-center gap-2 px-1">
      <span className="flex size-7 items-center justify-center rounded-lg bg-primary text-primary-foreground">
        <BrainCircuit className="size-4" />
      </span>
      <span className="font-semibold tracking-tight">DocuMind AI</span>
    </Link>
  );
}

function SidebarBody({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <div className="flex h-full flex-col gap-4 p-3">
      <Brand />
      <WorkspaceSwitcher />
      <div className="-mx-1 flex-1 overflow-y-auto px-1">
        <NavLinks onNavigate={onNavigate} />
      </div>
      <div className="space-y-1 border-t pt-3">
        <Link href="/settings" onClick={onNavigate} className="flex items-center gap-2.5 rounded-md px-2 py-1.5 text-sm text-sidebar-foreground/80 hover:bg-sidebar-accent/60 [&_svg]:size-4">
          <Settings /> Settings
        </Link>
        <UserMenu />
      </div>
    </div>
  );
}

function ModeBanner() {
  const caps = useQuery({ queryKey: ["caps"], queryFn: () => api<Capabilities>("/settings/capabilities"), staleTime: 300_000 });
  if (caps.data?.llm.mode !== "extractive") return null;
  return (
    <div className="border-b bg-warning/10 px-4 py-1.5 text-center text-xs text-foreground/80">
      <BookOpen className="mr-1 inline size-3.5" />
      No LLM provider is configured — answers are <strong>extractive</strong> (verbatim cited passages).{" "}
      <Link href="/settings?tab=ai" className="underline underline-offset-2">How to enable generation</Link>
    </div>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const path = usePathname();
  const fullBleed = path === "/chat" || path.startsWith("/chat/");
  return (
    <div className="flex h-dvh overflow-hidden">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-background focus:px-3 focus:py-1.5">Skip to content</a>
      <aside className="hidden h-full w-64 shrink-0 border-r bg-sidebar lg:block">
        <SidebarBody />
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="z-30 flex h-12 shrink-0 items-center gap-2 border-b bg-background/90 px-3 backdrop-blur lg:hidden">
          <Button variant="ghost" size="icon" aria-label="Open navigation" onClick={() => setOpen(true)}>
            <Menu className="size-5" />
          </Button>
          <Brand />
        </header>
        <Sheet open={open} onOpenChange={setOpen}>
          <SheetContent side="left" className="w-72 bg-sidebar p-0">
            <SheetTitle className="sr-only">Navigation</SheetTitle>
            <SidebarBody onNavigate={() => setOpen(false)} />
          </SheetContent>
        </Sheet>
        <ModeBanner />
        <main id="main" className={cn("min-h-0 flex-1", fullBleed ? "flex overflow-hidden" : "overflow-y-auto")}>
          {fullBleed ? children : <div className="mx-auto w-full max-w-7xl px-4 py-6 sm:px-6 lg:px-8">{children}</div>}
        </main>
      </div>
    </div>
  );
}
