"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Download, Loader2, LogOut, MonitorSmartphone, Trash2, XCircle } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { toast } from "sonner";

import { passwordSchema } from "@/components/auth-forms";
import { ConfirmAction, ErrorState, Field, LoadingRows, PageHeader } from "@/components/common";
import { DEFAULT_GENERATION, GenerationConfigForm } from "@/components/config-forms";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { useAuth, useWorkspaceId } from "@/lib/auth";
import { dateTime, errorMessage, relative } from "@/lib/format";
import type { Capabilities, GenerationConfig, Member, SessionInfo, Workspace } from "@/types/api";

function Profile() {
  const { user, reload } = useAuth();
  const [name, setName] = useState(user?.full_name ?? "");
  const save = useMutation({ mutationFn: () => api("/auth/me", { method: "PATCH", json: { full_name: name } }), onSuccess: () => { reload(); toast.success("Profile updated"); }, onError: (e) => toast.error(errorMessage(e)) });
  const resend = useMutation({ mutationFn: () => api("/auth/resend-verification", { method: "POST" }), onSuccess: () => toast.success("Verification email sent"), onError: (e) => toast.error(errorMessage(e)) });
  return (
    <Card className="max-w-xl">
      <CardHeader><CardTitle className="text-base">Profile</CardTitle></CardHeader>
      <CardContent className="space-y-3">
        <Field label="Full name" htmlFor="fn"><Input id="fn" value={name} onChange={(e) => setName(e.target.value)} maxLength={200} /></Field>
        <Field label="Email" htmlFor="em"><div className="flex items-center gap-2"><Input id="em" value={user?.email ?? ""} disabled />{user?.email_verified ? <Badge variant="outline" className="gap-1 text-success"><CheckCircle2 className="size-3" /> verified</Badge> : <Button variant="outline" size="sm" onClick={() => resend.mutate()} disabled={resend.isPending}>Verify</Button>}</div></Field>
        <Button onClick={() => save.mutate()} disabled={save.isPending}>Save</Button>
      </CardContent>
    </Card>
  );
}

function Security() {
  const qc = useQueryClient();
  const { logout } = useAuth();
  const router = useRouter();
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  const sessions = useQuery({ queryKey: ["sessions"], queryFn: () => api<SessionInfo[]>("/auth/sessions") });
  const strength = passwordSchema.safeParse(next);
  const change = useMutation({
    mutationFn: () => api("/auth/change-password", { json: { current_password: cur, new_password: next } }),
    onSuccess: () => { setCur(""); setNext(""); qc.invalidateQueries({ queryKey: ["sessions"] }); toast.success("Password changed. Other sessions were signed out."); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card>
        <CardHeader><CardTitle className="text-base">Change password</CardTitle></CardHeader>
        <CardContent className="space-y-3">
          <Field label="Current password" htmlFor="cp"><Input id="cp" type="password" autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} /></Field>
          <Field label="New password" htmlFor="np" error={next && !strength.success ? strength.error.issues[0].message : undefined}><Input id="np" type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} /></Field>
          <Button disabled={!cur || !strength.success || change.isPending} onClick={() => change.mutate()}>Change password</Button>
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle className="text-base">Active sessions</CardTitle><CardDescription>Refresh tokens are rotated on every use; reuse of an old token revokes all sessions.</CardDescription></CardHeader>
        <CardContent>
          {sessions.isPending ? <LoadingRows rows={2} /> : (
            <ul className="divide-y">
              {sessions.data?.map((s) => (
                <li key={s.id} className="flex items-center gap-3 py-2 text-sm">
                  <MonitorSmartphone className="size-4 text-muted-foreground" />
                  <div className="min-w-0 flex-1"><p className="truncate">{s.user_agent || "Unknown device"}</p><p className="text-xs text-muted-foreground">{s.ip_address} · signed in {relative(s.created_at)}</p></div>
                  {s.current ? <Badge variant="secondary">this device</Badge> : <Button variant="ghost" size="sm" onClick={() => api(`/auth/sessions/${s.id}`, { method: "DELETE" }).then(() => qc.invalidateQueries({ queryKey: ["sessions"] }))}>Revoke</Button>}
                </li>
              ))}
            </ul>
          )}
          <Button variant="outline" className="mt-3" onClick={async () => { await logout(); router.replace("/login"); }}><LogOut className="size-4" /> Sign out</Button>
        </CardContent>
      </Card>
    </div>
  );
}

function AiSettings() {
  const { workspace, canManage, reload } = useAuth();
  const caps = useQuery({ queryKey: ["caps"], queryFn: () => api<Capabilities>("/settings/capabilities") });
  const [gen, setGen] = useState<GenerationConfig>({ ...DEFAULT_GENERATION, ...(workspace?.settings?.ai ?? {}) } as GenerationConfig);
  const save = useMutation({ mutationFn: () => api(`/workspaces/${workspace!.id}`, { method: "PATCH", json: { settings: { ai: gen } } }), onSuccess: () => { reload(); toast.success("AI defaults saved for this workspace"); }, onError: (e) => toast.error(errorMessage(e)) });
  if (caps.isPending) return <LoadingRows />;
  if (caps.isError) return <ErrorState error={caps.error} />;
  const c = caps.data;
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card>
        <CardHeader><CardTitle className="text-base">Model providers</CardTitle><CardDescription>Configured on the server via environment variables. Keys are never sent to the browser or stored in the database.</CardDescription></CardHeader>
        <CardContent className="space-y-3">
          <p className="text-sm">Current mode: <Badge>{c.llm.mode === "llm" ? `LLM · ${c.llm.active_provider}:${c.llm.active_model}` : "Extractive (no LLM)"}</Badge></p>
          <ul className="divide-y text-sm">
            {c.llm.providers.map((p) => (
              <li key={p.id} className="flex items-center justify-between py-1.5"><span>{p.label}</span><span className="flex items-center gap-2 text-xs text-muted-foreground">{p.default_model}{p.configured ? <CheckCircle2 className="size-4 text-success" aria-label="configured" /> : <XCircle className="size-4" aria-label="not configured" />}</span></li>
            ))}
          </ul>
          <div className="rounded-md bg-muted p-3 text-xs">
            <p className="mb-1 font-medium">Enable generation</p>
            <p>Add one of these to <code>.env</code> and restart the API and worker:</p>
            <pre className="mt-1 whitespace-pre-wrap">{"OPENAI_API_KEY=…\n# or GEMINI_API_KEY=…\n# or ANTHROPIC_API_KEY=… + ANTHROPIC_MODEL=…\n# or OLLAMA_BASE_URL=http://localhost:11434"}</pre>
          </div>
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle className="text-base">Workspace answer defaults</CardTitle><CardDescription>Used by chat, reports and agents unless overridden.</CardDescription></CardHeader>
        <CardContent>
          <GenerationConfigForm value={gen} onChange={setGen} />
          <Button className="mt-3" disabled={!canManage || save.isPending} onClick={() => save.mutate()}>Save defaults</Button>
          {!canManage && <p className="mt-2 text-xs text-muted-foreground">Only admins can change workspace defaults.</p>}
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle className="text-base">Embeddings, reranking &amp; OCR</CardTitle></CardHeader>
        <CardContent className="space-y-1.5 text-sm">
          <p>Default embedding model: <strong>{c.embeddings.model}</strong> ({c.embeddings.dim}d · {c.embeddings.provider} · {c.embeddings.device})</p>
          <p>Reranker: <strong>{c.reranker.model}</strong> ({c.reranker.provider})</p>
          <p>OCR: {c.ocr.available ? <Badge variant="outline" className="text-success">Tesseract available</Badge> : <Badge variant="outline">not installed — scanned PDFs/images can&apos;t be read</Badge>}</p>
          <p>Uploads: up to {c.upload.max_mb} MB · {c.upload.types.join(", ")}</p>
          <p>Storage: {c.storage} · LangSmith tracing: {c.observability.langsmith ? "on" : "off"}</p>
          <p className="text-xs text-muted-foreground">Per-knowledge-base embedding, chunking and retrieval settings are on each knowledge base&apos;s Settings tab.</p>
        </CardContent>
      </Card>
    </div>
  );
}

function WorkspaceSettings() {
  const { workspace, canManage, reload, workspaces, setWorkspaceId } = useAuth();
  const router = useRouter();
  const [name, setName] = useState(workspace?.name ?? "");
  const [desc, setDesc] = useState(workspace?.description ?? "");
  const [retention, setRetention] = useState(workspace?.retention_days ? String(workspace.retention_days) : "");
  const save = useMutation({
    mutationFn: () => api<Workspace>(`/workspaces/${workspace!.id}`, { method: "PATCH", json: { name, description: desc, ...(retention ? { retention_days: Number(retention) } : {}) } }),
    onSuccess: () => { reload(); toast.success("Workspace updated"); }, onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card>
        <CardHeader><CardTitle className="text-base">Workspace</CardTitle></CardHeader>
        <CardContent className="space-y-3">
          <Field label="Name" htmlFor="wn"><Input id="wn" value={name} disabled={!canManage} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Description" htmlFor="wd"><Textarea id="wd" rows={2} value={desc} disabled={!canManage} onChange={(e) => setDesc(e.target.value)} /></Field>
          <Field label="Retention period (days)" htmlFor="wr" hint="Documents and conversations older than this are permanently deleted by the daily retention job. Leave empty to keep data indefinitely."><Input id="wr" type="number" min={1} max={3650} value={retention} disabled={!canManage} onChange={(e) => setRetention(e.target.value)} /></Field>
          <Button disabled={!canManage || save.isPending} onClick={() => save.mutate()}>Save</Button>
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle className="text-base">Data</CardTitle><CardDescription>Export metadata and your conversations, or delete the workspace.</CardDescription></CardHeader>
        <CardContent className="space-y-3">
          <Button variant="outline" disabled={!canManage} onClick={async () => {
            try {
              const data = await api(`/workspaces/${workspace!.id}/export`);
              const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
              Object.assign(document.createElement("a"), { href: url, download: `workspace-${workspace!.id}.json` }).click();
              URL.revokeObjectURL(url);
            } catch (e) { toast.error(errorMessage(e)); }
          }}><Download className="size-4" /> Export workspace data (JSON)</Button>
          {workspace?.is_personal ? <p className="text-xs text-muted-foreground">Your personal workspace cannot be deleted.</p> : workspace?.role === "owner" && (
            <ConfirmAction trigger={<Button variant="destructive"><Trash2 className="size-4" /> Delete workspace</Button>} title={`Delete “${workspace.name}”?`}
              description="All knowledge bases, documents, files, embeddings, conversations, reports and evaluations in this workspace are permanently deleted."
              onConfirm={async () => { await api(`/workspaces/${workspace.id}`, { method: "DELETE" }); await reload(); const other = workspaces.find((w) => w.id !== workspace.id); if (other) setWorkspaceId(other.id); router.replace("/dashboard"); }} />
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function Members() {
  const ws = useWorkspaceId();
  const { workspace, canManage, user } = useAuth();
  const qc = useQueryClient();
  const members = useQuery({ queryKey: ["members", ws], queryFn: () => api<Member[]>(`/workspaces/${ws}/members`) });
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("member");
  const add = useMutation({ mutationFn: () => api(`/workspaces/${ws}/members`, { json: { email, role } }), onSuccess: () => { setEmail(""); qc.invalidateQueries({ queryKey: ["members"] }); toast.success("Member added"); }, onError: (e) => toast.error(errorMessage(e)) });
  const setMemberRole = (uid: string, r: string) => api(`/workspaces/${ws}/members/${uid}`, { method: "PATCH", json: { role: r } }).then(() => qc.invalidateQueries({ queryKey: ["members"] })).catch((e) => toast.error(errorMessage(e)));
  return (
    <Card>
      <CardHeader><CardTitle className="text-base">Members</CardTitle><CardDescription>Owner &gt; Admin (manage members &amp; settings) &gt; Member (upload, chat, run workflows) &gt; Viewer (read-only).</CardDescription></CardHeader>
      <CardContent className="space-y-4">
        {workspace?.is_personal ? <p className="text-sm text-muted-foreground">Personal workspaces can&apos;t be shared. Create a team workspace from the workspace switcher to collaborate.</p> : canManage && (
          <form className="flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); add.mutate(); }}>
            <Input aria-label="Email" type="email" placeholder="colleague@company.com" className="w-64" value={email} onChange={(e) => setEmail(e.target.value)} />
            <Select value={role} onValueChange={setRole}><SelectTrigger className="w-28" aria-label="Role"><SelectValue /></SelectTrigger><SelectContent>{["admin", "member", "viewer"].map((r) => <SelectItem key={r} value={r} className="capitalize">{r}</SelectItem>)}</SelectContent></Select>
            <Button type="submit" disabled={!email || add.isPending}>Add member</Button>
          </form>
        )}
        {members.isPending ? <LoadingRows rows={2} /> : (
          <Table>
            <TableHeader><TableRow><TableHead>Member</TableHead><TableHead>Role</TableHead><TableHead>Joined</TableHead><TableHead /></TableRow></TableHeader>
            <TableBody>
              {members.data?.map((m) => (
                <TableRow key={m.user_id}>
                  <TableCell><p className="font-medium">{m.full_name || m.email}</p><p className="text-xs text-muted-foreground">{m.email}</p></TableCell>
                  <TableCell>{m.role === "owner" || !canManage ? <Badge variant="secondary" className="capitalize">{m.role}</Badge> : (
                    <Select value={m.role} onValueChange={(r) => setMemberRole(m.user_id, r)}><SelectTrigger size="sm" className="w-28" aria-label={`Role of ${m.email}`}><SelectValue /></SelectTrigger><SelectContent>{["admin", "member", "viewer"].map((r) => <SelectItem key={r} value={r} className="capitalize">{r}</SelectItem>)}</SelectContent></Select>
                  )}</TableCell>
                  <TableCell className="text-muted-foreground">{relative(m.created_at)}</TableCell>
                  <TableCell>{m.role !== "owner" && (canManage || m.user_id === user?.id) && (
                    <ConfirmAction trigger={<Button variant="ghost" size="sm">{m.user_id === user?.id ? "Leave" : "Remove"}</Button>} title={m.user_id === user?.id ? "Leave this workspace?" : `Remove ${m.email}?`} description="They lose access to all content in this workspace." confirmLabel={m.user_id === user?.id ? "Leave" : "Remove"}
                      onConfirm={async () => { await api(`/workspaces/${ws}/members/${m.user_id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["members"] }); }} />
                  )}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}

function AuditLog() {
  const ws = useWorkspaceId();
  const [page, setPage] = useState(1);
  const q = useQuery({ queryKey: ["audit", ws, page], queryFn: () => api<{ total: number; items: { id: string; action: string; resource_type: string | null; resource_id: string | null; ip_address: string | null; created_at: string; details: Record<string, unknown> }[] }>(`/workspaces/${ws}/audit-logs`, { query: { page, page_size: 50 } }) });
  if (q.isError) return <ErrorState error={q.error} />;
  if (q.isPending) return <LoadingRows />;
  return (
    <Card>
      <CardHeader><CardTitle className="text-base">Audit log</CardTitle><CardDescription>{q.data.total} events</CardDescription></CardHeader>
      <CardContent className="overflow-x-auto">
        <Table>
          <TableHeader><TableRow><TableHead>When</TableHead><TableHead>Action</TableHead><TableHead>Resource</TableHead><TableHead>IP</TableHead><TableHead>Details</TableHead></TableRow></TableHeader>
          <TableBody>{q.data.items.map((e) => <TableRow key={e.id}><TableCell className="whitespace-nowrap text-xs">{dateTime(e.created_at)}</TableCell><TableCell><code className="text-xs">{e.action}</code></TableCell><TableCell className="text-xs">{e.resource_type}</TableCell><TableCell className="text-xs">{e.ip_address}</TableCell><TableCell className="max-w-xs truncate text-xs text-muted-foreground">{Object.keys(e.details).length ? JSON.stringify(e.details) : ""}</TableCell></TableRow>)}</TableBody>
        </Table>
        <div className="mt-3 flex justify-end gap-2"><Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button><Button variant="outline" size="sm" disabled={page * 50 >= q.data.total} onClick={() => setPage(page + 1)}>Next</Button></div>
      </CardContent>
    </Card>
  );
}

function DemoData() {
  const ws = useWorkspaceId();
  const qc = useQueryClient();
  const { canWrite } = useAuth();
  const st = useQuery({ queryKey: ["demo", ws], queryFn: () => api<{ enabled: boolean; loaded: boolean; documents: number }>("/demo/status", { query: { workspace_id: ws } }) });
  const load = useMutation({ mutationFn: () => api("/demo/load", { json: { workspace_id: ws } }), onSuccess: () => { qc.invalidateQueries(); toast.success("Demo data loading"); }, onError: (e) => toast.error(errorMessage(e)) });
  return (
    <Card className="max-w-xl">
      <CardHeader><CardTitle className="text-base">Demo data</CardTitle><CardDescription>Fictional company documents (clearly labelled), a 10-question evaluation dataset and three preset configurations.</CardDescription></CardHeader>
      <CardContent className="space-y-3 text-sm">
        {!st.data?.enabled ? <p>Demo mode is disabled on this deployment.</p> : st.data.loaded ? (
          <>
            <p>Loaded: {st.data.documents} demo documents.</p>
            <ConfirmAction trigger={<Button variant="destructive" disabled={!canWrite}>Remove demo data</Button>} title="Remove demo data?" description="The demo knowledge base, its documents and preset configurations are deleted."
              onConfirm={async () => { await api("/demo", { method: "DELETE", query: { workspace_id: ws } }); qc.invalidateQueries(); toast.success("Demo data removed"); }} />
          </>
        ) : <Button disabled={!canWrite || load.isPending} onClick={() => load.mutate()}>{load.isPending && <Loader2 className="size-4 animate-spin" />} Load demo data</Button>}
      </CardContent>
    </Card>
  );
}

function SettingsInner() {
  const sp = useSearchParams();
  const router = useRouter();
  const { canManage } = useAuth();
  const tab = sp.get("tab") ?? "profile";
  const tabs: [string, string][] = [["profile", "Profile"], ["security", "Security"], ["ai", "AI & models"], ["workspace", "Workspace"], ["members", "Members"], ...(canManage ? [["audit", "Audit log"] as [string, string]] : []), ["demo", "Demo data"]];
  return (
    <div>
      <PageHeader title="Settings" />
      <Tabs value={tab} onValueChange={(v) => router.replace(`/settings?tab=${v}`)}>
        <TabsList className="mb-4 flex h-auto w-full flex-wrap justify-start">{tabs.map(([v, l]) => <TabsTrigger key={v} value={v}>{l}</TabsTrigger>)}</TabsList>
        <TabsContent value="profile"><Profile /></TabsContent>
        <TabsContent value="security"><Security /></TabsContent>
        <TabsContent value="ai"><AiSettings /></TabsContent>
        <TabsContent value="workspace"><WorkspaceSettings /></TabsContent>
        <TabsContent value="members"><Members /></TabsContent>
        {canManage && <TabsContent value="audit"><AuditLog /></TabsContent>}
        <TabsContent value="demo"><DemoData /></TabsContent>
      </Tabs>
    </div>
  );
}

export default function SettingsPage() {
  return <Suspense fallback={<LoadingRows rows={6} />}><SettingsInner /></Suspense>;
}
