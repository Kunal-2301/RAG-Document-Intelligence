from __future__ import annotations

import uuid


def test_kb_crud_and_validation(api):
    kb = api.create_kb("Contracts", description="All contracts", instructions="Answer formally.")
    assert kb["embedding_model"] == "hash-lexical-384" and kb["embedding_dim"] == 384
    assert kb["chunking_config"]["strategy"] == "structure"
    dup = api.post("/api/v1/knowledge-bases", json={"workspace_id": api.workspace_id, "name": "Contracts"})
    assert dup.status_code == 409
    bad = api.post(
        "/api/v1/knowledge-bases",
        json={
            "workspace_id": api.workspace_id,
            "name": "X",
            "chunking_config": {"chunk_size": 100, "chunk_overlap": 200},
        },
    )
    assert bad.status_code == 422
    unknown_key = api.post(
        "/api/v1/knowledge-bases",
        json={"workspace_id": api.workspace_id, "name": "Y", "retrieval_config": {"top_k": 5, "evil": True}},
    )
    assert unknown_key.status_code == 422

    r = api.patch(
        f"/api/v1/knowledge-bases/{kb['id']}",
        json={"name": "Legal", "status": "archived", "chunking_config": {"strategy": "parent_child"}},
    )
    assert r.status_code == 200 and r.json()["name"] == "Legal" and r.json()["status"] == "archived"
    assert r.json()["notice"]
    listed = api.get("/api/v1/knowledge-bases", params={"workspace_id": api.workspace_id}).json()
    assert [k["name"] for k in listed] == ["Legal"]
    assert api.delete(f"/api/v1/knowledge-bases/{kb['id']}").status_code == 200
    assert api.get(f"/api/v1/knowledge-bases/{kb['id']}").status_code == 404


def test_tenant_isolation(api, other_api, demo_corpus):
    kb = api.create_kb("Private")
    up = api.upload(
        kb["id"], [("leadership-meeting-2025-01-14.txt", demo_corpus["leadership-meeting-2025-01-14.txt"])]
    )
    doc_id = up["uploaded"][0]["id"]
    conv = api.post(
        "/api/v1/chat/conversations",
        json={"workspace_id": api.workspace_id, "knowledge_base_ids": [kb["id"]]},
    ).json()
    # Every resource of user A is invisible (404, not 403) to user B.
    for url in [
        f"/api/v1/knowledge-bases/{kb['id']}",
        f"/api/v1/documents/{doc_id}",
        f"/api/v1/documents/{doc_id}/chunks",
        f"/api/v1/documents/{doc_id}/file",
        f"/api/v1/documents/{doc_id}/pages",
        f"/api/v1/chat/conversations/{conv['id']}",
        f"/api/v1/workspaces/{api.workspace_id}",
    ]:
        assert other_api.get(url).status_code == 404, url
    assert other_api.get("/api/v1/documents", params={"workspace_id": api.workspace_id}).status_code == 404
    assert other_api.delete(f"/api/v1/documents/{doc_id}").status_code == 404
    assert other_api.patch(f"/api/v1/knowledge-bases/{kb['id']}", json={"name": "pwned"}).status_code == 404
    # B cannot smuggle A's KB into B's own workspace scope
    r = other_api.post(
        "/api/v1/chat/conversations",
        json={"workspace_id": other_api.workspace_id, "knowledge_base_ids": [kb["id"]]},
    )
    assert r.status_code == 404
    r = other_api.post(
        "/api/v1/search",
        json={"workspace_id": other_api.workspace_id, "query": "lidar", "knowledge_base_ids": [kb["id"]]},
    )
    assert r.status_code == 404
    r = other_api.post(
        "/api/v1/documents",
        data={"knowledge_base_id": kb["id"]},
        files=[("files", ("x.txt", b"hello world text", "text/plain"))],
    )
    assert r.status_code == 404
    # B's searches in B's workspace never return A's chunks
    other_kb = other_api.create_kb("Mine")
    other_api.upload(
        other_kb["id"], [("note.txt", b"Completely unrelated note about gardening and tomatoes.")]
    )
    res = other_api.post(
        "/api/v1/search", json={"workspace_id": other_api.workspace_id, "query": "lidar supplier Vantor"}
    ).json()
    assert all(r["document_id"] != doc_id for r in res["results"])


def test_rbac_roles(client, api, other_api):
    ws = api.post("/api/v1/workspaces", json={"name": "Team"}).json()
    assert ws["role"] == "owner"
    r = api.post(f"/api/v1/workspaces/{ws['id']}/members", json={"email": other_api.email, "role": "viewer"})
    assert r.status_code == 201
    # viewer can read but not write
    assert other_api.get(f"/api/v1/workspaces/{ws['id']}").json()["role"] == "viewer"
    denied = other_api.post("/api/v1/knowledge-bases", json={"workspace_id": ws["id"], "name": "nope"})
    assert denied.status_code == 403
    assert other_api.patch(f"/api/v1/workspaces/{ws['id']}", json={"name": "x"}).status_code == 403
    # promote to member → can create KB, still cannot manage members
    assert (
        api.patch(
            f"/api/v1/workspaces/{ws['id']}/members/{_uid(other_api)}", json={"role": "member"}
        ).status_code
        == 200
    )
    assert (
        other_api.post("/api/v1/knowledge-bases", json={"workspace_id": ws["id"], "name": "ok"}).status_code
        == 201
    )
    assert (
        other_api.post(f"/api/v1/workspaces/{ws['id']}/members", json={"email": api.email}).status_code == 403
    )
    # owner cannot be removed; personal workspaces cannot be shared or deleted
    assert other_api.delete(f"/api/v1/workspaces/{ws['id']}/members/{_uid(api)}").status_code == 403
    assert (
        api.post(
            f"/api/v1/workspaces/{api.workspace_id}/members", json={"email": other_api.email}
        ).status_code
        == 400
    )
    assert api.delete(f"/api/v1/workspaces/{api.workspace_id}").status_code == 400
    # member can leave
    assert other_api.delete(f"/api/v1/workspaces/{ws['id']}/members/{_uid(other_api)}").status_code == 200
    assert other_api.get(f"/api/v1/workspaces/{ws['id']}").status_code == 404
    logs = api.get(f"/api/v1/workspaces/{ws['id']}/audit-logs").json()
    assert {"workspace.member_add", "workspace.member_role", "workspace.member_remove"} <= {
        i["action"] for i in logs["items"]
    }


def test_workspace_ai_settings_validated(api):
    ok = api.patch(
        f"/api/v1/workspaces/{api.workspace_id}",
        json={"settings": {"ai": {"answer_style": "concise", "temperature": 0.3}}},
    )
    assert ok.status_code == 200 and ok.json()["settings"]["ai"]["answer_style"] == "concise"
    bad = api.patch(
        f"/api/v1/workspaces/{api.workspace_id}", json={"settings": {"ai": {"api_key": "sk-123"}}}
    )
    assert bad.status_code == 422


def _uid(a) -> str:
    return a.get("/api/v1/auth/me").json()["id"]


def test_unknown_ids_404(api):
    assert api.get(f"/api/v1/knowledge-bases/{uuid.uuid4()}").status_code == 404
    assert api.get("/api/v1/knowledge-bases/not-a-uuid").status_code == 422
