from __future__ import annotations

import pytest


@pytest.fixture
def demo_kb(api, demo_corpus):
    kb = api.create_kb("Demo", instructions="Prefer the most recent document when sources conflict.")
    assert not api.upload(kb["id"], list(demo_corpus.items()))["errors"]
    return kb


def _conv(api, kb, **kw):
    r = api.post(
        "/api/v1/chat/conversations",
        json={"workspace_id": api.workspace_id, "knowledge_base_ids": [kb["id"]], **kw},
    )
    assert r.status_code == 201
    return r.json()


def test_extractive_chat_without_llm(api, demo_kb):
    conv = _conv(api, demo_kb)
    events, done = api.ask(conv["id"], "What is the API rate limit per key?")
    names = [e for e, _ in events]
    assert names[0] == "start" and "retrieval" in names and names[-1] == "done"
    assert done["generation_mode"] == "extractive"
    assert "600 requests per minute" in done["content"]
    assert done["evidence_quality"] in ("strong", "moderate", "weak")
    used = [c for c in done["citations"] if c["used_in_answer"]]
    assert used and used[0]["file_name"] == "fleetwise-api-reference.html" and used[0]["valid"]
    full = api.get(f"/api/v1/chat/conversations/{conv['id']}").json()
    assert [m["role"] for m in full["messages"]] == ["user", "assistant"]
    assert full["title"].startswith("What is the API rate limit")
    ex = api.get(f"/api/v1/retrieval/executions/{done['retrieval_execution_id']}").json()
    assert ex["stages"]["generation"]["mode"] == "extractive"
    assert ex["answer"]["id"] == done["id"]


def test_insufficient_evidence(api, demo_kb):
    conv = _conv(api, demo_kb)
    _, done = api.ask(
        conv["id"],
        "What is the boiling point of liquid nitrogen on Jupiter?",
        retrieval={"min_relevance": 0.95},
    )
    assert done["evidence_quality"] == "insufficient"
    assert "couldn't find evidence" in done["content"]


def test_llm_chat_streams_and_validates(api, demo_kb, fake_llm):
    conv = _conv(api, demo_kb)
    events, done = api.ask(conv["id"], "How long do employees have to return equipment?")
    tokens = [d["text"] for e, d in events if e == "token"]
    assert len(tokens) > 1  # streamed in pieces
    assert done["generation_mode"] == "llm" and done["model"] == "fake-model"
    assert "[S1]" in done["content"]
    s1 = next(c for c in done["citations"] if c["marker"] == 1)
    assert s1["valid"] and s1["used_in_answer"]
    assert done["evidence_details"]["verification"]["recommendation"] in ("accept", "revise")
    # the planner + generation + judge were all called
    assert any("prepare search queries" in c for c in fake_llm.calls)


def test_hallucinated_citations_are_removed_and_flagged(api, demo_kb, fake_llm):
    fake_llm.answer_mode = "hallucinate"
    fake_llm.judge_verdict = "unsupported"
    conv = _conv(api, demo_kb)
    _, done = api.ask(conv["id"], "What was the revenue?")
    assert "[S99]" not in done["content"]
    assert 99 in done["evidence_details"]["validation"]["invalid_markers"]
    s1 = next(c for c in done["citations"] if c["marker"] == 1)
    assert s1["valid"] is False  # "999 billion" is not in the source
    assert done["evidence_quality"] in ("weak", "insufficient")
    assert done["evidence_details"]["verification"]["recommendation"] == "regenerate"


def test_exfiltration_links_neutralised(api, demo_kb, fake_llm):
    fake_llm.answer_mode = "inject_link"
    conv = _conv(api, demo_kb)
    _, done = api.ask(conv["id"], "Where are the details?")
    assert "evil.example" not in done["content"]


def test_follow_up_uses_history(api, demo_kb):
    conv = _conv(api, demo_kb)
    api.ask(conv["id"], "Who is the lidar supplier qualification candidate Vantor Optics?")
    _, done = api.ask(conv["id"], "When is it on track for?")
    ex = api.get(f"/api/v1/retrieval/executions/{done['retrieval_execution_id']}").json()
    assert ex["stages"]["query_plan"]["planner"] == "heuristic:followup"
    assert "Q3 2025" in done["content"]


def test_conversation_management_and_export(api, demo_kb):
    conv = _conv(api, demo_kb)
    api.ask(conv["id"], "What is the Premium plan price?")
    r = api.patch(f"/api/v1/chat/conversations/{conv['id']}", json={"title": "Pricing"})
    assert r.json()["title"] == "Pricing"
    md = api.get(f"/api/v1/chat/conversations/{conv['id']}/export", params={"format": "md"})
    assert md.status_code == 200 and "# Pricing" in md.text and "[S" in md.text
    js = api.get(f"/api/v1/chat/conversations/{conv['id']}/export", params={"format": "json"}).json()
    assert len(js["messages"]) == 2
    listing = api.get("/api/v1/chat/conversations", params={"workspace_id": api.workspace_id}).json()
    assert listing["items"][0]["message_count"] == 2
    assert api.post(f"/api/v1/chat/conversations/{conv['id']}/clear").status_code == 200
    assert api.get(f"/api/v1/chat/conversations/{conv['id']}").json()["messages"] == []
    assert api.delete(f"/api/v1/chat/conversations/{conv['id']}").status_code == 200
    assert api.get(f"/api/v1/chat/conversations/{conv['id']}").status_code == 404


def test_document_scoped_chat_and_multi_kb(api, demo_corpus):
    kb1, kb2 = api.create_kb("Contracts"), api.create_kb("Policies")
    api.upload(kb1["id"], [("helios-msa-2024.docx", demo_corpus["helios-msa-2024.docx"])])
    api.upload(kb2["id"], [("remote-work-policy.docx", demo_corpus["remote-work-policy.docx"])])
    conv = api.post(
        "/api/v1/chat/conversations",
        json={"workspace_id": api.workspace_id, "knowledge_base_ids": [kb1["id"], kb2["id"]]},
    ).json()
    _, done = api.ask(conv["id"], "What is the internet reimbursement and the payment term for invoices?")
    files = {c["file_name"] for c in done["citations"]}
    assert {"helios-msa-2024.docx", "remote-work-policy.docx"} <= files
    doc_id = api.get("/api/v1/documents", params={"workspace_id": api.workspace_id, "q": "remote"}).json()[
        "items"
    ][0]["id"]
    conv2 = api.post(
        "/api/v1/chat/conversations", json={"workspace_id": api.workspace_id, "document_ids": [doc_id]}
    ).json()
    _, done2 = api.ask(conv2["id"], "What are the payment terms?")
    assert {c["document_id"] for c in done2["citations"]} <= {doc_id}


def test_invalid_override_rejected(api, demo_kb):
    conv = _conv(api, demo_kb)
    r = api.post(
        f"/api/v1/chat/conversations/{conv['id']}/messages",
        json={"content": "x", "retrieval": {"top_k": 999}},
    )
    assert r.status_code == 422


def test_deleting_document_scrubs_citations(api, demo_kb):
    conv = _conv(api, demo_kb)
    _, done = api.ask(conv["id"], "What is the API rate limit per key?")
    doc_id = next(c for c in done["citations"] if c["used_in_answer"])["document_id"]
    api.delete(f"/api/v1/documents/{doc_id}")
    msgs = api.get(f"/api/v1/chat/conversations/{conv['id']}").json()["messages"]
    for c in msgs[1]["citations"]:
        if c["document_id"] is None:
            assert c["excerpt"] == "[source document deleted]"


def test_stream_emits_heartbeats_while_blocked(api, demo_kb, monkeypatch):
    """Proxies drop idle SSE streams; slow stages must not leave the connection silent."""
    import time

    from app.ai.retrieval.engine import RetrievalEngine
    from app.services import chat as chat_svc

    original = RetrievalEngine.retrieve

    def slow(self, *a, **kw):
        time.sleep(0.4)
        return original(self, *a, **kw)

    monkeypatch.setattr(chat_svc, "HEARTBEAT_SECONDS", 0.05)
    monkeypatch.setattr(RetrievalEngine, "retrieve", slow)
    conv = _conv(api, demo_kb)
    r = api.post(
        f"/api/v1/chat/conversations/{conv['id']}/messages", json={"content": "What is the API rate limit?"}
    )
    assert ": keep-alive" in r.text
    assert "event: done" in r.text
