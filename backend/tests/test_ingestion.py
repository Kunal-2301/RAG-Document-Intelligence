from __future__ import annotations

import io
import zipfile

from sqlalchemy import func, select

from app.core.db import session_scope
from app.models import Chunk, ChunkEmbedding, DocumentPage


def test_all_formats_ingest(api, demo_corpus):
    kb = api.create_kb("Demo")
    res = api.upload(kb["id"], list(demo_corpus.items()))
    assert not res["errors"], res["errors"]
    docs = api.get("/api/v1/documents", params={"workspace_id": api.workspace_id, "page_size": 50}).json()
    assert docs["total"] == len(demo_corpus)
    by_name = {d["file_name"]: d for d in docs["items"]}
    for name, d in by_name.items():
        assert d["status"] == "completed", (name, d["error"])
        assert d["chunk_count"] > 0
    pdf = by_name["northwind-annual-report-2024.pdf"]
    assert pdf["title"] == "Northwind Robotics Annual Report 2024"
    assert pdf["page_count"] >= 1 and pdf["language"] == "en"
    assert pdf["doc_metadata"]["tables"] >= 1
    pptx = by_name["product-roadmap-2025.pptx"]
    assert pptx["page_count"] == 4 and pptx["doc_metadata"]["page_unit"] == "slide"
    xlsx = by_name["regional-shipments-2024.xlsx"]
    assert xlsx["doc_metadata"]["sheets"] == ["Shipments 2024", "Notes"]
    html_doc = by_name["fleetwise-api-reference.html"]
    assert any("hidden" in w for w in html_doc["doc_metadata"]["warnings"])

    # spreadsheet chunks keep sheet + row references
    chunks = api.get(f"/api/v1/documents/{xlsx['id']}/chunks").json()["items"]
    table = next(c for c in chunks if c["kind"] == "table")
    assert table["chunk_metadata"]["sheet"] == "Shipments 2024" and table["chunk_metadata"]["row_start"] >= 2
    # slides keep slide numbers and speaker notes
    slides = api.get(f"/api/v1/documents/{pptx['id']}/chunks").json()["items"]
    assert {c["page_start"] for c in slides} == {1, 2, 3, 4}
    assert any("Speaker notes" in c["content"] for c in slides)
    # extracted text preview
    pages = api.get(f"/api/v1/documents/{pdf['id']}/pages").json()
    assert "84.2" in pages[0]["text"]
    with session_scope() as db:
        n_emb = db.scalar(select(func.count()).select_from(ChunkEmbedding))
        n_retrievable = db.scalar(select(func.count()).select_from(Chunk).where(Chunk.is_retrievable))
        assert n_emb == n_retrievable
        assert db.scalar(select(func.min(ChunkEmbedding.dim))) == 384


def test_parent_child_chunking(api, demo_corpus):
    kb = api.create_kb(
        "PC",
        chunking_config={
            "strategy": "parent_child",
            "chunk_size": 64,
            "chunk_overlap": 10,
            "parent_chunk_size": 400,
        },
    )
    long_section = " ".join(
        f"Paragraph sentence {i} explains how warehouse robots coordinate charging, missions and safety checks."
        for i in range(40)
    )
    doc = f"# Operations handbook\n\n## Fleet operations\n\n{long_section}\n\n## Maintenance\n\n{long_section}\n"
    up = api.upload(kb["id"], [("handbook.md", doc.encode())])
    doc_id = up["uploaded"][0]["id"]
    chunks = api.get(f"/api/v1/documents/{doc_id}/chunks", params={"page_size": 200}).json()["items"]
    parents = [c for c in chunks if c["kind"] == "parent"]
    children = [c for c in chunks if c["kind"] == "child"]
    assert parents and children
    assert all(not p["is_retrievable"] for p in parents)
    assert {c["parent_id"] for c in children} <= {p["id"] for p in parents}


def test_semantic_and_recursive_chunking(api, demo_corpus):
    for strategy in ("semantic", "recursive"):
        kb = api.create_kb(
            f"KB-{strategy}", chunking_config={"strategy": strategy, "chunk_size": 120, "chunk_overlap": 20}
        )
        up = api.upload(kb["id"], [("report.pdf", demo_corpus["northwind-annual-report-2024.pdf"])])
        d = api.get(f"/api/v1/documents/{up['uploaded'][0]['id']}").json()
        assert d["status"] == "completed" and d["chunk_count"] >= 3, d


def test_upload_validation(api):
    kb = api.create_kb("Val")
    bad = api.post(
        "/api/v1/documents",
        data={"knowledge_base_id": kb["id"]},
        files=[
            ("files", ("evil.exe", b"MZ\x90\x00", "application/octet-stream")),
            ("files", ("fake.pdf", b"this is not a pdf", "application/pdf")),
            ("files", ("empty.txt", b"", "text/plain")),
            ("files", ("binary.txt", b"\x00\x01\x02\x03" * 10, "text/plain")),
            ("files", ("../../etc/passwd.txt", b"path traversal attempt content", "text/plain")),
        ],
    )
    assert bad.status_code == 201
    body = bad.json()
    codes = {e["file_name"]: e["code"] for e in body["errors"]}
    assert codes["evil.exe"] == "unsupported_media_type"
    assert codes["fake.pdf"] == "content_mismatch"
    assert codes["empty.txt"] == "empty_file"
    assert codes["binary.txt"] == "content_mismatch"
    assert [d["file_name"] for d in body["uploaded"]] == ["passwd.txt"]  # sanitised, stored under server key


def test_zip_bomb_rejected(api):
    kb = api.create_kb("Bomb")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<x/>")
        z.writestr("word/document.xml", "0" * (40 * 1024 * 1024))
    r = api.post(
        "/api/v1/documents",
        data={"knowledge_base_id": kb["id"]},
        files=[("files", ("bomb.docx", buf.getvalue(), "application/octet-stream"))],
    )
    assert r.json()["errors"][0]["code"] == "unsafe_file"


def test_duplicate_detection_and_versions(api, demo_corpus):
    kb = api.create_kb("Dup")
    data = demo_corpus["leadership-meeting-2025-01-14.txt"]
    first = api.upload(kb["id"], [("notes.txt", data)])["uploaded"][0]
    dup = api.upload(kb["id"], [("copy.txt", data)])
    assert dup["errors"][0]["code"] == "duplicate_document"
    r = api.post(
        f"/api/v1/documents/{first['id']}/versions",
        files={
            "file": ("notes.txt", b"Updated notes: the Rotterdam line starts in July 2025.", "text/plain")
        },
    )
    assert r.status_code == 201
    versions = api.get(f"/api/v1/documents/{first['id']}/versions").json()
    assert [v["version"] for v in versions] == [2, 1]
    chunks = api.get(f"/api/v1/documents/{first['id']}/chunks").json()["items"]
    assert "July 2025" in chunks[0]["content"]
    wrong_type = api.post(
        f"/api/v1/documents/{first['id']}/versions", files={"file": ("x.md", b"# hi there", "text/markdown")}
    )
    assert wrong_type.status_code == 400


def test_failed_parse_then_retry(api):
    kb = api.create_kb("Fail")
    # A PDF header with garbage body: passes sniffing, fails parsing.
    up = api.upload(kb["id"], [("broken.pdf", b"%PDF-1.4\n%garbage that is not a real pdf\n")])
    doc = api.get(f"/api/v1/documents/{up['uploaded'][0]['id']}").json()
    assert doc["status"] == "failed" and doc["error"]
    jobs = api.get(f"/api/v1/documents/{doc['id']}/jobs").json()
    assert jobs[0]["status"] == "failed"
    retry = api.post(f"/api/v1/documents/{doc['id']}/retry")
    assert retry.status_code == 200
    assert len(api.get(f"/api/v1/documents/{doc['id']}/jobs").json()) == 2
    assert api.post(f"/api/v1/documents/{doc['id']}/cancel").status_code == 400  # nothing active


def test_delete_document_removes_everything(api, demo_corpus):
    import os

    from app.core.config import get_settings

    kb = api.create_kb("Del")
    up = api.upload(kb["id"], [("report.pdf", demo_corpus["northwind-annual-report-2024.pdf"])])
    doc_id = up["uploaded"][0]["id"]
    storage_dir = os.path.join(get_settings().storage_local_path, "ws", api.workspace_id, "docs", doc_id)
    assert os.path.isdir(storage_dir)
    assert api.delete(f"/api/v1/documents/{doc_id}").status_code == 200
    assert not os.path.exists(storage_dir)
    with session_scope() as db:
        for model in (Chunk, ChunkEmbedding, DocumentPage):
            assert db.scalar(select(func.count()).select_from(model)) == 0
    res = api.post("/api/v1/search", json={"workspace_id": api.workspace_id, "query": "revenue 84.2"}).json()
    assert res["results"] == []


def test_download_headers_prevent_xss(api):
    kb = api.create_kb("Dl")
    html = b"<html><body><script>alert(1)</script><p>Hello content paragraph for testing.</p></body></html>"
    up = api.upload(kb["id"], [("page.html", html)])
    r = api.get(f"/api/v1/documents/{up['uploaded'][0]['id']}/file", params={"inline": True})
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith("attachment")
    assert "sandbox" in r.headers["content-security-policy"]


def test_pdf_page_render_with_highlight(api, demo_corpus):
    kb = api.create_kb("Render")
    up = api.upload(kb["id"], [("report.pdf", demo_corpus["northwind-annual-report-2024.pdf"])])
    doc_id = up["uploaded"][0]["id"]
    chunks = api.get(f"/api/v1/documents/{doc_id}/chunks").json()["items"]
    target = next(c for c in chunks if "Gross margin" in c["content"])
    r = api.get(f"/api/v1/documents/{doc_id}/pages/1/render", params={"highlight_chunk": target["id"]})
    assert r.status_code == 200 and r.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert int(r.headers["x-highlight-count"]) >= 1
    assert 0 < float(r.headers["x-highlight-y"]) < 1


def test_plain_text_headings_are_detected(api, demo_corpus):
    kb = api.create_kb("Txt")
    up = api.upload(
        kb["id"], [("leadership-meeting-2025-01-14.txt", demo_corpus["leadership-meeting-2025-01-14.txt"])]
    )
    doc = api.get(f"/api/v1/documents/{up['uploaded'][0]['id']}").json()
    assert doc["title"] == "Leadership meeting notes — 14 January 2025"
    sections = {c["section"] for c in api.get(f"/api/v1/documents/{doc['id']}/chunks").json()["items"]}
    assert any(s and s.endswith("› Action items") for s in sections)
    assert any(s and s.endswith("› Lidar supply") for s in sections)
