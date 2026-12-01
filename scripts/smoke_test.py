#!/usr/bin/env python3
"""End-to-end smoke test against a running DocuMind AI stack (real worker, real models).

Walks the 17-step journey from the project spec:
 register → login → workspace → knowledge base → upload → processing → ask → retrieval → answer → citations
 → open citation → evaluation run → compare runs → report → export → delete documents → verify removal.

Usage:  backend/.venv/bin/python scripts/smoke_test.py --base http://localhost:3010
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.demo.generate import demo_files  # noqa: E402

PASSWORD = "Smoke-Test-Passw0rd!"
CSRF = {"X-Requested-With": "documind"}


class Smoke:
    def __init__(self, base: str) -> None:
        self.c = httpx.Client(base_url=base.rstrip("/") + "/api/v1", timeout=120)
        self.h: dict[str, str] = {}
        self.t0 = time.perf_counter()
        self.step = 0

    def ok(self, msg: str) -> None:
        self.step += 1
        print(f"  ✓ {self.step:>2}. {msg}  ({time.perf_counter() - self.t0:.1f}s)")

    def call(self, method: str, url: str, expect: int = 200, **kw) -> httpx.Response:
        r = self.c.request(method, url, headers={**self.h, **CSRF, **kw.pop("headers", {})}, **kw)
        if r.status_code != expect:
            raise SystemExit(f"\n✗ {method} {url} → {r.status_code} (expected {expect}):\n{r.text[:800]}")
        return r

    def wait(self, what: str, fn, timeout: float = 300, every: float = 2.0):
        end = time.time() + timeout
        while time.time() < end:
            v = fn()
            if v:
                return v
            time.sleep(every)
        raise SystemExit(f"\n✗ timed out waiting for {what}")

    def sse(self, url: str, body: dict) -> list[tuple[str, dict]]:
        events = []
        with self.c.stream("POST", url, json=body, headers={**self.h, **CSRF}) as r:
            if r.status_code != 200:
                raise SystemExit(f"✗ stream {url} → {r.status_code}: {r.read()[:400]!r}")
            buf = ""
            for chunk in r.iter_text():
                buf += chunk
                while "\n\n" in buf:
                    block, buf = buf.split("\n\n", 1)
                    ev = next((ln[6:].strip() for ln in block.splitlines() if ln.startswith("event:")), None)
                    data = next((ln[5:].strip() for ln in block.splitlines() if ln.startswith("data:")), None)
                    if ev and data:
                        events.append((ev, json.loads(data)))
        return events


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3000")
    ap.add_argument("--keep", action="store_true", help="keep the created user/workspace data")
    a = ap.parse_args()
    s = Smoke(a.base)
    email = f"smoke-{uuid.uuid4().hex[:8]}@example.com"
    print(f"DocuMind AI smoke test → {a.base}  (user {email})")

    s.call("POST", "/auth/register", 201, json={"email": email, "password": PASSWORD, "full_name": "Smoke Test"})
    s.ok("register")
    r = s.call("POST", "/auth/login", json={"email": email, "password": PASSWORD})
    s.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    s.call("GET", "/auth/me")
    s.ok("login + protected route")

    ws = s.call("POST", "/workspaces", 201, json={"name": "Smoke workspace"}).json()["id"]
    s.ok("create workspace")
    kb = s.call("POST", "/knowledge-bases", 201, json={"workspace_id": ws, "name": "Smoke KB"}).json()["id"]
    s.ok("create knowledge base")

    files = demo_files()
    up = s.call("POST", "/documents", 201, data={"knowledge_base_id": kb},
                files=[("files", (n, b, "application/octet-stream")) for n, b in files]).json()
    assert not up["errors"], up["errors"]
    s.ok(f"upload {len(up['uploaded'])} documents (PDF, DOCX, XLSX, PPTX, CSV, HTML, MD, TXT)")

    def all_done():
        items = s.call("GET", "/documents", params={"workspace_id": ws, "page_size": 50}).json()["items"]
        st = {d["status"] for d in items}
        if "failed" in st:
            raise SystemExit("✗ ingestion failed: " + "; ".join(f"{d['file_name']}: {d['error']}" for d in items if d["error"]))
        return items if st == {"completed"} else None

    docs = s.wait("ingestion", all_done, timeout=600)
    s.ok(f"processing completed ({sum(d['chunk_count'] for d in docs)} chunks, "
         f"avg {sum(d['processing_ms'] for d in docs) // len(docs)} ms/doc)")

    conv = s.call("POST", "/chat/conversations", 201, json={"workspace_id": ws, "knowledge_base_ids": [kb]}).json()["id"]
    events = s.sse(f"/chat/conversations/{conv}/messages", {"content": "Which supplier provided most of the lidar units, and what share?"})
    names = [e for e, _ in events]
    done = next(d for e, d in events if e == "done")
    assert "retrieval" in names and "token" in names, names
    s.ok(f"ask question (SSE: {len(events)} events, mode={done['generation_mode']}, evidence={done['evidence_quality']})")
    ex = s.call("GET", f"/retrieval/executions/{done['retrieval_execution_id']}").json()
    assert {"dense", "sparse", "hybrid", "rerank", "selected"} <= set(ex["results"]), ex["results"].keys()
    s.ok(f"hybrid retrieval traced (rerank: {ex['stages']['rerank'].get('type')} / {ex['stages']['rerank'].get('model')})")
    assert "Lumora" in done["content"], done["content"][:300]
    s.ok("answer grounded in evidence (mentions Lumora)")
    used = [c for c in done["citations"] if c["used_in_answer"]]
    assert used and all(c["valid"] for c in used), used
    s.ok(f"{len(used)} citation(s) returned and validated → {used[0]['file_name']} p.{used[0]['page']}")
    img = s.call("GET", f"/documents/{used[0]['document_id']}/pages/{used[0]['page'] or 1}/render",
                 params={"highlight_chunk": used[0]["chunk_id"]})
    assert img.content[:4] == b"\x89PNG" and int(img.headers["x-highlight-count"]) >= 1
    s.ok(f"open citation: page rendered with {img.headers['x-highlight-count']} highlighted region(s)")

    name_to_id = {d["file_name"]: d["id"] for d in docs}
    from app.demo.generate import DEMO_EVAL_QUESTIONS

    ds = s.call("POST", "/evaluations/datasets", 201, json={"workspace_id": ws, "knowledge_base_id": kb, "name": "Smoke set"}).json()["id"]
    for q in DEMO_EVAL_QUESTIONS[:6]:
        s.call("POST", f"/evaluations/datasets/{ds}/questions", 201, json={
            "question": q["question"], "expected_answer": q["expected_answer"], "expected_facts": q["expected_facts"],
            "expected_document_ids": [name_to_id[f] for f in q["expected_files"]]})
    runs = []
    for cfg in ({"method": "hybrid"}, {"method": "dense", "rerank": False, "use_mmr": False}):
        runs.append(s.call("POST", "/evaluations/runs", 201, json={"dataset_id": ds, "name": cfg["method"], "retrieval": cfg}).json()["id"])
    finished = [s.wait("evaluation", lambda rid=rid: (r := s.call("GET", f"/evaluations/runs/{rid}").json())["status"] == "completed" and r, 600)
                for rid in runs]
    m = {r["name"]: r["metrics"] for r in finished}
    s.ok("evaluation runs: " + " | ".join(f"{k}: hit@5={v['hit@5']:.2f} mrr={v['mrr']:.2f} faith={v.get('faithfulness', 0):.2f}" for k, v in m.items()))
    cmp_ = s.call("GET", "/evaluations/compare", params={"run_ids": ",".join(runs)}).json()
    assert "retrieval.method" in cmp_["config_diff"]
    s.ok(f"compare runs (best MRR: {next(r['name'] for r in cmp_['runs'] if r['id'] == cmp_['best']['mrr'])})")

    rep = s.call("POST", "/reports", 201, json={"workspace_id": ws, "title": "Smoke report", "report_type": "executive_summary",
                                                "topic": "Northwind Robotics performance and risks", "knowledge_base_ids": [kb]}).json()["id"]
    report = s.wait("report", lambda: (r := s.call("GET", f"/reports/{rep}").json())["status"] in ("completed", "failed") and r, 600)
    assert report["status"] == "completed", report["error"]
    s.ok(f"generate report ({len(report['sections'])} sections, {sum(len(x['citations']) for x in report['sections'])} citations)")
    for fmt, magic in (("md", b"# "), ("pdf", b"%PDF"), ("docx", b"PK")):
        assert s.call("GET", f"/reports/{rep}/export", params={"format": fmt}).content.startswith(magic)
    s.ok("export report as Markdown, PDF and DOCX")

    for d in docs:
        s.call("DELETE", f"/documents/{d['id']}")
    s.ok(f"delete {len(docs)} documents")
    left = s.call("GET", "/documents", params={"workspace_id": ws}).json()["total"]
    hits = s.call("POST", "/search", json={"workspace_id": ws, "query": "lidar supplier"}).json()["results"]
    msgs = s.call("GET", f"/chat/conversations/{conv}").json()["messages"]
    assert left == 0 and hits == [] and all(c["excerpt"] == "[source document deleted]" for c in msgs[1]["citations"])
    s.ok("data removed: no documents, no search hits, citation excerpts scrubbed")

    if not a.keep:
        s.call("DELETE", f"/workspaces/{ws}")
    print(f"\nAll {s.step} smoke checks passed in {time.perf_counter() - s.t0:.1f}s.")


if __name__ == "__main__":
    main()
