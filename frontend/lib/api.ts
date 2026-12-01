import type { JsonObject } from "@/types/api";

// API client. The access token lives in memory only; the refresh token is an httpOnly, SameSite=Strict
// cookie scoped to /api/v1/auth. A single in-flight refresh is shared by concurrent 401s.

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: unknown,
    public requestId?: string,
  ) {
    super(message);
  }
}

let accessToken: string | null = null;
let refreshing: Promise<string | null> | null = null;
let refreshTimer: ReturnType<typeof setTimeout> | null = null;
const listeners = new Set<(token: string | null) => void>();

export function getAccessToken() {
  return accessToken;
}

export function onTokenChange(fn: (token: string | null) => void) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function setAccessToken(token: string | null, expiresIn?: number) {
  accessToken = token;
  if (refreshTimer) clearTimeout(refreshTimer);
  if (token && expiresIn) {
    // refresh a minute before expiry so streaming requests never start with a stale token
    refreshTimer = setTimeout(() => void refreshAccessToken(), Math.max(10, expiresIn - 60) * 1000);
  }
  listeners.forEach((l) => l(token));
}

export function refreshAccessToken(): Promise<string | null> {
  if (!refreshing) {
    refreshing = fetch("/api/v1/auth/refresh", {
      method: "POST",
      credentials: "same-origin",
      headers: { "X-Requested-With": "documind" },
    })
      .then(async (r) => {
        if (!r.ok) {
          setAccessToken(null);
          return null;
        }
        const j = await r.json();
        setAccessToken(j.access_token, j.expires_in);
        return j.access_token as string;
      })
      .catch(() => null)
      .finally(() => {
        refreshing = null;
      });
  }
  return refreshing;
}

type Opts = {
  method?: string;
  json?: unknown;
  form?: FormData;
  query?: Record<string, string | number | boolean | undefined | null | string[]>;
  signal?: AbortSignal;
  raw?: boolean;
};

export function buildUrl(path: string, query?: Opts["query"]) {
  const url = path.startsWith("/api/") ? path : `/api/v1${path}`;
  if (!query) return url;
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null || v === "") continue;
    if (Array.isArray(v)) v.forEach((x) => sp.append(k, x));
    else sp.set(k, String(v));
  }
  const qs = sp.toString();
  return qs ? `${url}?${qs}` : url;
}

async function toError(r: Response): Promise<ApiError> {
  try {
    const body = await r.json();
    const e = body?.error;
    if (e) return new ApiError(r.status, e.code, e.message, e.details, e.request_id);
  } catch {
    /* non-JSON body */
  }
  return new ApiError(r.status, "http_error", r.statusText || `Request failed (${r.status})`);
}

export async function apiFetch(path: string, opts: Opts = {}, retried = false): Promise<Response> {
  const headers: Record<string, string> = { "X-Requested-With": "documind" };
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  let body: BodyInit | undefined;
  if (opts.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.json);
  } else if (opts.form) {
    body = opts.form;
  }
  const r = await fetch(buildUrl(path, opts.query), {
    method: opts.method ?? (body ? "POST" : "GET"),
    headers,
    body,
    signal: opts.signal,
    credentials: "same-origin",
  });
  if (r.status === 401 && !retried && !path.startsWith("/auth/login") && !path.startsWith("/auth/refresh")) {
    const t = await refreshAccessToken();
    if (t) return apiFetch(path, opts, true);
  }
  if (!r.ok) throw await toError(r);
  return r;
}

export async function api<T = unknown>(path: string, opts: Opts = {}): Promise<T> {
  const r = await apiFetch(path, opts);
  if (r.status === 204) return undefined as T;
  const ct = r.headers.get("content-type") ?? "";
  return (ct.includes("application/json") ? r.json() : r.text()) as Promise<T>;
}

/** Download an authenticated file (export endpoints) via a blob URL. */
export async function download(path: string, query?: Opts["query"], fallbackName = "download") {
  const r = await apiFetch(path, { query });
  const cd = r.headers.get("content-disposition") ?? "";
  const name = /filename="?([^";]+)"?/.exec(cd)?.[1] ?? fallbackName;
  const blob = await r.blob();
  const url = URL.createObjectURL(blob);
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

/** Fetch an authenticated image as an object URL (for <img>, which cannot send bearer headers). */
export async function blobUrl(path: string, query?: Opts["query"]): Promise<{ url: string; headers: Headers }> {
  const r = await apiFetch(path, { query });
  return { url: URL.createObjectURL(await r.blob()), headers: r.headers };
}

export type SSEEvent = { event: string; data: JsonObject };

/** POST and consume a text/event-stream response (fetch-based so we can send JSON + auth headers). */
export async function streamSSE(path: string, json: unknown, onEvent: (e: SSEEvent) => void, signal?: AbortSignal) {
  const r = await apiFetch(path, { method: "POST", json, signal });
  if (!r.body) throw new ApiError(500, "no_stream", "The server did not return a stream");
  const reader = r.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx: number;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      let event = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
      }
      if (data.length) {
        try {
          onEvent({ event, data: JSON.parse(data.join("\n")) });
        } catch {
          onEvent({ event, data: { raw: data.join("\n") } });
        }
      }
    }
  }
}

/** EventSource for GET SSE endpoints; passes the short-lived access token as a query param. */
export function eventSource(path: string, query: Record<string, string>) {
  return new EventSource(buildUrl(path, { ...query, access_token: accessToken ?? "" }));
}

/** Multipart upload with real progress (XHR), sharing the same auth + refresh behaviour. */
export function uploadWithProgress(
  form: FormData,
  onProgress: (fraction: number) => void,
  retried = false,
): Promise<JsonObject> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/v1/documents");
    xhr.setRequestHeader("X-Requested-With", "documind");
    if (accessToken) xhr.setRequestHeader("Authorization", `Bearer ${accessToken}`);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onerror = () => reject(new ApiError(0, "network_error", "Network error during upload"));
    xhr.onload = async () => {
      let body: JsonObject | null = null;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        /* ignore */
      }
      if (xhr.status === 401 && !retried) {
        const t = await refreshAccessToken();
        if (t) return uploadWithProgress(form, onProgress, true).then(resolve, reject);
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body ?? {});
      else reject(new ApiError(xhr.status, body?.error?.code ?? "http_error", body?.error?.message ?? `Upload failed (${xhr.status})`, body?.error?.details));
    };
    xhr.send(form);
  });
}
