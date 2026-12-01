import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, ApiError, buildUrl, setAccessToken, streamSSE } from "@/lib/api";

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

describe("api client", () => {
  beforeEach(() => setAccessToken("expired"));
  afterEach(() => vi.restoreAllMocks());

  it("refreshes once on 401 and retries with the new token", async () => {
    const calls: { url: string; auth?: string }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
      const auth = (init.headers as Record<string, string>)?.Authorization;
      calls.push({ url, auth });
      if (url.endsWith("/auth/refresh")) return json(200, { access_token: "fresh", expires_in: 900 });
      return auth === "Bearer fresh" ? json(200, { ok: true }) : json(401, { error: { code: "unauthorized", message: "expired" } });
    }));
    const [a, b] = await Promise.all([api("/workspaces"), api("/auth/me")]);
    expect(a).toEqual({ ok: true });
    expect(b).toEqual({ ok: true });
    expect(calls.filter((c) => c.url.endsWith("/auth/refresh"))).toHaveLength(1); // single-flight refresh
  });

  it("raises ApiError with the server error envelope", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json(409, { error: { code: "duplicate_document", message: "Already there", request_id: "r1" } })));
    await expect(api("/documents")).rejects.toMatchObject({ status: 409, code: "duplicate_document", message: "Already there", requestId: "r1" });
    await expect(api("/documents")).rejects.toBeInstanceOf(ApiError);
  });

  it("builds query strings, skipping empty values and repeating arrays", () => {
    expect(buildUrl("/documents", { workspace_id: "w", q: "", page: 2, ids: ["a", "b"], x: undefined })).toBe("/api/v1/documents?workspace_id=w&page=2&ids=a&ids=b");
  });

  it("parses server-sent events split across chunks", async () => {
    setAccessToken("t");
    const enc = new TextEncoder();
    const stream = new ReadableStream({
      start(c) {
        c.enqueue(enc.encode('event: token\ndata: {"text":"Hel'));
        c.enqueue(enc.encode('lo"}\n\nevent: done\ndata: {"id":"m1"}\n\n'));
        c.close();
      },
    });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(stream, { status: 200, headers: { "content-type": "text/event-stream" } })));
    const events: { event: string; data: unknown }[] = [];
    await streamSSE("/chat/conversations/c/messages", { content: "hi" }, (e) => events.push(e));
    expect(events).toEqual([{ event: "token", data: { text: "Hello" } }, { event: "done", data: { id: "m1" } }]);
  });
});
