from __future__ import annotations

import io
import json

import pytest

from app.ai.evaluation.metrics import Gold, Retrieved, contains_fact, retrieval_metrics, token_f1


@pytest.fixture
def demo(api):
    r = api.post("/api/v1/demo/load", json={"workspace_id": api.workspace_id})
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------------------ metric unit tests
def test_retrieval_metrics_math():
    g = Gold(expected_chunk_ids={"b", "d"})
    ranked = [Retrieved(x, "doc", "") for x in ["a", "b", "c", "d"]]
    m = retrieval_metrics(ranked, g, ks=(1, 3, 5))
    assert m["mrr"] == 0.5
    assert m["hit@1"] == 0.0 and m["hit@3"] == 1.0
    assert m["precision@3"] == pytest.approx(1 / 3) and m["recall@3"] == 0.5 and m["recall@5"] == 1.0
    # DCG@5 = 1/log2(3) + 1/log2(5); IDCG = 1 + 1/log2(3)
    import math

    assert m["ndcg@5"] == pytest.approx((1 / math.log2(3) + 1 / math.log2(5)) / (1 + 1 / math.log2(3)))


def test_doc_level_relevance_with_facts():
    g = Gold(expected_document_ids={"d1"}, expected_facts=["84.2"])
    ranked = [
        Retrieved("x", "d1", "Products and robots."),
        Retrieved("y", "d1", "Revenue was $84.2 million."),
        Retrieved("z", "d2", "Revenue was $84.2 million."),
    ]
    m = retrieval_metrics(ranked, g, ks=(1, 3))
    assert m["mrr"] == 0.5 and m["doc_recall@1"] == 1.0


def test_fact_matching_and_f1():
    assert contains_fact("payable within 30 days.", "30 days")
    assert contains_fact("Revenue was $84,200,000", "84200000")
    assert not contains_fact("payable within 45 days.", "30 days")
    assert token_f1("the cat sat", "the cat sat") == 1.0 and token_f1("x", "y") == 0.0


# ------------------------------------------------------------------ evaluation API
def test_demo_eval_run_and_comparison(api, demo):
    ds = api.get(f"/api/v1/evaluations/datasets/{demo['dataset_id']}").json()
    assert ds["question_count"] == 10
    configs = api.get("/api/v1/experiments/configs", params={"workspace_id": api.workspace_id}).json()
    assert len(configs) == 3
    exp = api.post(
        "/api/v1/experiments",
        json={
            "dataset_id": demo["dataset_id"],
            "name": "Hybrid vs dense",
            "config_ids": [c["id"] for c in configs],
        },
    )
    assert exp.status_code == 201, exp.text
    exp = api.get(f"/api/v1/experiments/{exp.json()['id']}").json()
    assert exp["status"] == "completed" and len(exp["runs"]) == 3
    for r in exp["runs"]:
        assert r["status"] == "completed", r["error"]
        m = r["metrics"]
        for key in (
            "hit@5",
            "mrr",
            "ndcg@5",
            "recall@5",
            "precision@5",
            "faithfulness",
            "fact_recall",
            "citation_validity",
            "answer_relevance",
            "context_relevance",
            "composite",
            "latency_ms",
        ):
            assert key in m, key
        assert r["config"]["embedding"]["model"] == "hash-lexical-384"  # reproducibility snapshot
        assert r["config"]["chunking"]["strategy"] == "structure"
    assert exp["best_run_id"]
    hybrid = next(r for r in exp["runs"] if "hybrid" in r["name"])
    assert hybrid["metrics"]["hit@5"] >= 0.8
    cmp = api.get(
        "/api/v1/evaluations/compare", params={"run_ids": ",".join(r["id"] for r in exp["runs"])}
    ).json()
    assert "retrieval.method" in cmp["config_diff"] and cmp["best"]["mrr"] in {r["id"] for r in exp["runs"]}
    assert len(cmp["questions"]) == 10
    detail = api.get(f"/api/v1/evaluations/runs/{hybrid['id']}").json()
    assert len(detail["results"]) == 10 and all(r["retrieval_execution_id"] for r in detail["results"])


def test_dataset_crud_import_export(api, demo):
    ds_id = demo["dataset_id"]
    exported = api.get(f"/api/v1/evaluations/datasets/{ds_id}/export").json()
    assert exported["format"] == "documind.eval.v1" and exported["questions"][0]["expected_sources"]
    new = api.post(
        "/api/v1/evaluations/datasets",
        json={
            "workspace_id": api.workspace_id,
            "knowledge_base_id": demo["knowledge_base_id"],
            "name": "Copy",
        },
    ).json()
    r = api.post(
        f"/api/v1/evaluations/datasets/{new['id']}/import",
        files={"file": ("d.json", json.dumps(exported).encode(), "application/json")},
    )
    assert r.json()["imported"] == 10 and not r.json()["warnings"]
    csv_body = "question,expected_answer,expected_sources,expected_facts\nWhat is the uptime SLA?,99.9%,fleetwise-user-guide.md;nope.pdf,99.9%\n"
    r = api.post(
        f"/api/v1/evaluations/datasets/{new['id']}/import",
        files={"file": ("d.csv", io.BytesIO(csv_body.encode()), "text/csv")},
    )
    assert r.json()["imported"] == 1 and "nope.pdf" in r.json()["warnings"][0]
    q = api.post(
        f"/api/v1/evaluations/datasets/{new['id']}/questions",
        json={"question": "Who is the CEO?", "expected_facts": ["Maya Okafor"]},
    )
    assert q.status_code == 201
    assert (
        api.delete(f"/api/v1/evaluations/datasets/{new['id']}/questions/{q.json()['id']}").status_code == 200
    )
    bad = api.post(
        f"/api/v1/evaluations/datasets/{new['id']}/import",
        files={"file": ("x.json", b"{not json", "application/json")},
    )
    assert bad.status_code == 422
    empty = api.post(
        "/api/v1/evaluations/datasets",
        json={
            "workspace_id": api.workspace_id,
            "knowledge_base_id": demo["knowledge_base_id"],
            "name": "Empty",
        },
    ).json()
    assert api.post("/api/v1/evaluations/runs", json={"dataset_id": empty["id"]}).status_code == 400


def test_adhoc_run_with_llm_and_judge(api, demo, fake_llm):
    r = api.post(
        "/api/v1/evaluations/runs",
        json={"dataset_id": demo["dataset_id"], "use_llm_judge": True, "retrieval": {"top_k": 4}},
    )
    assert r.status_code == 201
    run = api.get(f"/api/v1/evaluations/runs/{r.json()['id']}").json()
    assert run["status"] == "completed" and run["config"]["answer_model"] == "fake:fake-model"
    assert "judge_faithfulness" in run["metrics"]


# ------------------------------------------------------------------ reports
def test_report_generation_edit_export(api, demo):
    r = api.post(
        "/api/v1/reports",
        json={
            "workspace_id": api.workspace_id,
            "title": "Northwind risk review",
            "report_type": "research",
            "topic": "Northwind Robotics risks and outlook",
            "knowledge_base_ids": [demo["knowledge_base_id"]],
        },
    )
    assert r.status_code == 201, r.text
    rep = api.get(f"/api/v1/reports/{r.json()['id']}").json()
    assert rep["status"] == "completed", rep["error"]
    secs = rep["sections"]
    assert [s["title"] for s in secs][:2] == ["Executive summary", "Background"]
    assert all(s["status"] == "completed" for s in secs)
    findings = next(s for s in secs if s["title"] == "Key findings")
    assert "[S" in findings["content"] and findings["citations"]
    markers = [c["marker"] for s in secs for c in s["citations"]]
    assert min(markers) == 1  # global numbering
    # edit then regenerate a single section
    e = api.patch(
        f"/api/v1/reports/{rep['id']}/sections/{findings['id']}", json={"content": "Edited text only."}
    )
    assert e.json()["edited"] and e.json()["citations"] == []
    api.post(f"/api/v1/reports/{rep['id']}/sections/{findings['id']}/regenerate")
    again = api.get(f"/api/v1/reports/{rep['id']}").json()
    regen = next(s for s in again["sections"] if s["id"] == findings["id"])
    assert not regen["edited"] and "[S" in regen["content"]
    md = api.get(f"/api/v1/reports/{rep['id']}/export", params={"format": "md"})
    assert md.status_code == 200 and "## Sources" in md.text and "# Northwind risk review" in md.text
    pdf = api.get(f"/api/v1/reports/{rep['id']}/export", params={"format": "pdf"})
    assert pdf.content[:5] == b"%PDF-"
    docx = api.get(f"/api/v1/reports/{rep['id']}/export", params={"format": "docx"})
    assert docx.content[:2] == b"PK"
    import pymupdf

    text = pymupdf.open(stream=pdf.content, filetype="pdf")[0].get_text()
    assert "Northwind risk review" in text
    custom = api.post(
        "/api/v1/reports",
        json={
            "workspace_id": api.workspace_id,
            "title": "C",
            "report_type": "custom",
            "topic": "lidar",
            "sections": [],
        },
    )
    assert custom.status_code == 422


# ------------------------------------------------------------------ analytics, demo, health
def test_analytics_reflect_real_data(api, demo):
    a = api.get("/api/v1/analytics/overview", params={"workspace_id": api.workspace_id}).json()
    assert a["totals"]["documents"] == 11 and a["totals"]["processed"] == 11
    assert a["totals"]["ingestion_success_rate"] == 1.0
    assert sum(t["count"] for t in a["by_type"]) == 11
    assert a["uploads_over_time"][-1]["uploads"] == 11 and len(a["uploads_over_time"]) == 30
    assert {s["stage"] for s in a["stage_latency"]} >= {"extracting", "embedding"}
    d = api.get("/api/v1/analytics/dashboard", params={"workspace_id": api.workspace_id}).json()
    assert d["counts"]["documents"] == 11 and len(d["recent_documents"]) == 6


def test_demo_load_remove(api, demo):
    assert api.post("/api/v1/demo/load", json={"workspace_id": api.workspace_id}).status_code == 409
    st = api.get("/api/v1/demo/status", params={"workspace_id": api.workspace_id}).json()
    assert st["loaded"] and st["documents"] == 11
    assert api.delete("/api/v1/demo", params={"workspace_id": api.workspace_id}).status_code == 200
    assert api.get("/api/v1/documents", params={"workspace_id": api.workspace_id}).json()["total"] == 0
    assert api.get("/api/v1/experiments/configs", params={"workspace_id": api.workspace_id}).json() == []


def test_health_and_capabilities(client, api):
    assert client.get("/api/v1/health/live").json() == {"status": "ok"}
    ready = client.get("/api/v1/health/ready").json()
    assert ready["checks"]["database"] == "ok"
    caps = api.get("/api/v1/settings/capabilities").json()
    assert caps["llm"]["mode"] == "extractive"
    blob = json.dumps(caps).lower()
    assert "sk-" not in blob and "api_key" not in blob
    r = client.get("/api/v1/health/live")
    assert r.headers["x-request-id"] and r.headers["x-content-type-options"] == "nosniff"
