from __future__ import annotations

import pytest


@pytest.fixture
def demo(api, demo_corpus):
    kb = api.create_kb("Demo")
    assert not api.upload(kb["id"], list(demo_corpus.items()))["errors"]
    docs = api.get("/api/v1/documents", params={"workspace_id": api.workspace_id, "page_size": 50}).json()[
        "items"
    ]
    return kb, {d["file_name"]: d["id"] for d in docs}


def _run(api, **body):
    r = api.post("/api/v1/intelligence/runs", json={"workspace_id": api.workspace_id, **body})
    assert r.status_code == 201, r.text
    run = api.get(f"/api/v1/intelligence/runs/{r.json()['id']}").json()
    return run


def test_comparison_finds_contract_changes(api, demo):
    kb, docs = demo
    run = _run(
        api,
        kind="comparison",
        document_ids=[docs["helios-msa-2024.docx"], docs["helios-msa-2025-amended.docx"]],
    )
    assert run["status"] == "completed", run["error"]
    out = run["output"]
    changes = out["pairs"][0]["changes"]
    pairs = {(c["before"], c["after"]) for c in changes}
    assert (
        ("36", "48") in pairs
        and ("$229", "$215") in pairs
        and ("45", "30") in pairs
        and ("10%", "15%") in pairs
    )
    assert any(c["type"] == "removed" and "convenience" in c["before"] for c in changes)
    assert "[S1]" in out["summary_markdown"] and out["sources"]
    assert [s["node"] for s in run["steps"]] == ["load", "align_and_diff", "analyze", "finalize"]


def test_summary_types_extractive(api, demo):
    kb, docs = demo
    for kind in ("tldr", "executive", "key_points", "detailed"):
        run = _run(
            api, kind="summary", summary_type=kind, document_ids=[docs["northwind-annual-report-2024.pdf"]]
        )
        assert run["status"] == "completed", run["error"]
        out = run["output"]
        assert out["mode"] == "extractive" and "[S" in out["summary_markdown"], kind
        assert out["validation"]["invalid_markers"] == []
    run = _run(
        api,
        kind="summary",
        summary_type="action_items",
        document_ids=[docs["leadership-meeting-2025-01-14.txt"]],
    )
    md = run["output"]["summary_markdown"]
    assert "Vantor Optics qualification plan" in md and "31 January 2025" in md


def test_timeline_is_chronological(api, demo):
    kb, docs = demo
    run = _run(api, kind="timeline", document_ids=[docs["leadership-meeting-2025-01-14.txt"]])
    events = run["output"]["events"]
    dates = [e["date"] for e in events]
    assert dates == sorted(dates) and "2025-01-31" in dates and "2025-02-28" in dates
    assert all(e["source"] >= 1 for e in events)


def test_document_analysis(api, demo):
    kb, docs = demo
    run = _run(api, kind="analysis", document_ids=[docs["helios-msa-2024.docx"]])
    out = run["output"]
    assert out["document_type"]["type"] == "contract"
    assert "Helios Hospital Group" in out["structure"]["entities"]["organizations"]
    assert out["suggested_queries"] and out["structure"]["outline"]


def test_extraction_heuristic_and_llm(api, demo, fake_llm):
    kb, docs = demo
    from app.ai.providers.llm import set_test_llm

    set_test_llm(None)  # heuristic path first
    run = _run(
        api, kind="extraction", schema_template="contract", document_ids=[docs["helios-msa-2024.docx"]]
    )
    out = run["output"]
    assert out["mode"] == "heuristic"
    assert out["data"]["effective_date"] == "2024-03-01"
    assert "45 days" in out["data"]["payment_terms"]

    class JsonLLM(type(fake_llm)):
        def _reply(self, messages):
            import json

            if "Extract these fields" in messages[-1]["content"]:
                self.calls.append("extract")
                if len([c for c in self.calls if c == "extract"]) == 1:
                    return "not json at all"  # forces the bounded repair loop
                return json.dumps(
                    {
                        "fields": {
                            "payment_terms": {
                                "value": "Invoices are payable within 45 days.",
                                "sources": ["S1"],
                            },
                            "effective_date": {"value": "2024-03-01", "sources": []},
                        }
                    }
                )
            return super()._reply(messages)

    llm = JsonLLM()
    set_test_llm(llm)
    run = _run(
        api,
        kind="extraction",
        fields=[
            {"name": "payment_terms", "type": "string", "description": "payment deadline"},
            {"name": "effective_date", "type": "date"},
        ],
        document_ids=[docs["helios-msa-2024.docx"]],
    )
    out = run["output"]
    assert out["mode"] == "llm" and out["attempts"] == 2  # one repair
    assert out["result"]["effective_date"]["supported"] is False  # no citation → not supported
    assert out["data"]["payment_terms"]


def test_research_with_human_approval(api, demo):
    kb, docs = demo
    run = _run(
        api,
        kind="research",
        question="What are the lidar supply risks and what is being done about them?",
        require_approval=True,
        knowledge_base_ids=[kb["id"]],
    )
    assert run["status"] == "awaiting_approval"
    subs = run["output"]["sub_questions"]
    assert subs
    r = api.post(
        f"/api/v1/intelligence/runs/{run['id']}/approve",
        json={"sub_questions": subs + ["When will the second lidar supplier be qualified?"]},
    )
    assert r.status_code == 200
    done = api.get(f"/api/v1/intelligence/runs/{run['id']}").json()
    assert done["status"] == "completed", done["error"]
    out = done["output"]
    assert "Research report" in out["report_markdown"] and out["sources"]
    assert any("Lumora" in s["excerpt"] or "Vantor" in s["excerpt"] for s in out["sources"])
    assert out["verification"]["recommendation"] in ("accept", "revise", "regenerate")
    nodes = [s["node"] for s in done["steps"] if s["node"] != "log"]
    assert nodes[-3:] == ["synthesize", "verify", "finalize"]


def test_research_with_llm(api, demo, fake_llm):
    kb, _ = demo
    run = _run(
        api,
        kind="research",
        question="What was revenue and gross margin in 2024?",
        knowledge_base_ids=[kb["id"]],
    )
    assert run["status"] == "completed", run["error"]
    assert run["output"]["mode"] == "llm" and run["output"]["sources"]


def test_run_validation_and_isolation(api, other_api, demo):
    kb, docs = demo
    bad = api.post(
        "/api/v1/intelligence/runs",
        json={
            "workspace_id": api.workspace_id,
            "kind": "comparison",
            "document_ids": [docs["helios-msa-2024.docx"]],
        },
    )
    assert bad.status_code == 422
    run = _run(api, kind="timeline", knowledge_base_ids=[kb["id"]])
    assert other_api.get(f"/api/v1/intelligence/runs/{run['id']}").status_code == 404
    assert api.post(f"/api/v1/intelligence/runs/{run['id']}/cancel").status_code == 400
    listing = api.get(
        "/api/v1/intelligence/runs", params={"workspace_id": api.workspace_id, "kind": "timeline"}
    ).json()
    assert listing["total"] == 1
