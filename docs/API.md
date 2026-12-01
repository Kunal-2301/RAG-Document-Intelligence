# API reference

All endpoints are versioned under `/api/v1`. Interactive docs: `/api/docs` (Swagger UI) and `/api/redoc`;
the machine-readable schema is committed as [`openapi.json`](openapi.json) (regenerate with `scripts/export_openapi.py`).

**Conventions**

- Auth: `Authorization: Bearer <access token>` (15 min). Refresh via `POST /auth/refresh` using the httpOnly
  `dm_refresh` cookie (SameSite=Strict, path `/api/v1/auth`) plus the header `X-Requested-With: documind` (CSRF guard).
- Errors: `{"error": {"code", "message", "details", "request_id"}}` with conventional status codes; resources
  outside your workspaces return **404** (not 403) so existence is never leaked.
- Pagination: `page`, `page_size` → `{items, total, page, page_size}`.
- Streaming (SSE): `POST /chat/conversations/{id}/messages` emits `start`, `status`, `retrieval`, `token`*, `reset`?,
  `done` | `error`. `GET /documents/events` and `GET /intelligence/runs/{id}/events` accept `?access_token=` because
  `EventSource` cannot set headers (only on `/events` paths).

## analytics

| Method | Path | Summary |
| --- | --- | --- |
| `GET` | `/api/v1/analytics/overview` | Overview |
| `GET` | `/api/v1/analytics/dashboard` | Dashboard |

## auth

| Method | Path | Summary |
| --- | --- | --- |
| `POST` | `/api/v1/auth/register` | Register |
| `POST` | `/api/v1/auth/login` | Login |
| `POST` | `/api/v1/auth/refresh` | Refresh |
| `POST` | `/api/v1/auth/logout` | Logout |
| `POST` | `/api/v1/auth/forgot-password` | Forgot Password |
| `POST` | `/api/v1/auth/reset-password` | Reset Password |
| `POST` | `/api/v1/auth/verify-email` | Verify Email |
| `POST` | `/api/v1/auth/resend-verification` | Resend Verification |
| `GET` | `/api/v1/auth/me` | Me |
| `PATCH` | `/api/v1/auth/me` | Update Me |
| `POST` | `/api/v1/auth/change-password` | Change Password |
| `GET` | `/api/v1/auth/sessions` | Sessions |
| `DELETE` | `/api/v1/auth/sessions/{session_id}` | Revoke Session |

## chat

| Method | Path | Summary |
| --- | --- | --- |
| `POST` | `/api/v1/chat/conversations` | Create Conversation |
| `GET` | `/api/v1/chat/conversations` | List Conversations |
| `GET` | `/api/v1/chat/conversations/{conv_id}` | Get Conversation |
| `PATCH` | `/api/v1/chat/conversations/{conv_id}` | Update Conversation |
| `DELETE` | `/api/v1/chat/conversations/{conv_id}` | Delete Conversation |
| `POST` | `/api/v1/chat/conversations/{conv_id}/clear` | Clear Conversation |
| `POST` | `/api/v1/chat/conversations/{conv_id}/messages` | Ask |
| `GET` | `/api/v1/chat/conversations/{conv_id}/export` | Export Conversation |

## demo

| Method | Path | Summary |
| --- | --- | --- |
| `GET` | `/api/v1/demo/status` | Status |
| `POST` | `/api/v1/demo/load` | Load |
| `DELETE` | `/api/v1/demo` | Remove |

## documents

| Method | Path | Summary |
| --- | --- | --- |
| `POST` | `/api/v1/documents` | Upload Documents |
| `GET` | `/api/v1/documents` | List Documents |
| `GET` | `/api/v1/documents/events` | Document Events |
| `GET` | `/api/v1/documents/{doc_id}` | Get Document |
| `PATCH` | `/api/v1/documents/{doc_id}` | Update Document |
| `DELETE` | `/api/v1/documents/{doc_id}` | Delete Document |
| `POST` | `/api/v1/documents/{doc_id}/reprocess` | Reprocess |
| `POST` | `/api/v1/documents/{doc_id}/retry` | Retry |
| `POST` | `/api/v1/documents/{doc_id}/cancel` | Cancel |
| `POST` | `/api/v1/documents/{doc_id}/versions` | New Version |
| `GET` | `/api/v1/documents/{doc_id}/versions` | Versions |
| `GET` | `/api/v1/documents/{doc_id}/jobs` | Jobs |
| `GET` | `/api/v1/documents/{doc_id}/pages` | Pages |
| `GET` | `/api/v1/documents/{doc_id}/chunks` | Chunks |
| `GET` | `/api/v1/documents/{doc_id}/chunks/{chunk_id}` | Chunk |
| `GET` | `/api/v1/documents/{doc_id}/file` | Download |
| `GET` | `/api/v1/documents/{doc_id}/pages/{page_number}/render` | Render Page |

## evaluation

| Method | Path | Summary |
| --- | --- | --- |
| `GET` | `/api/v1/evaluations/datasets` | List Datasets |
| `POST` | `/api/v1/evaluations/datasets` | Create Dataset |
| `GET` | `/api/v1/evaluations/datasets/{ds_id}` | Get Dataset |
| `PATCH` | `/api/v1/evaluations/datasets/{ds_id}` | Update Dataset |
| `DELETE` | `/api/v1/evaluations/datasets/{ds_id}` | Delete Dataset |
| `POST` | `/api/v1/evaluations/datasets/{ds_id}/questions` | Add Question |
| `PATCH` | `/api/v1/evaluations/datasets/{ds_id}/questions/{q_id}` | Update Question |
| `DELETE` | `/api/v1/evaluations/datasets/{ds_id}/questions/{q_id}` | Delete Question |
| `GET` | `/api/v1/evaluations/datasets/{ds_id}/export` | Export Dataset |
| `POST` | `/api/v1/evaluations/datasets/{ds_id}/import` | Import Dataset |
| `POST` | `/api/v1/evaluations/runs` | Start Run |
| `GET` | `/api/v1/evaluations/runs` | List Runs |
| `GET` | `/api/v1/evaluations/runs/{run_id}` | Get Run |
| `DELETE` | `/api/v1/evaluations/runs/{run_id}` | Delete Run |
| `POST` | `/api/v1/evaluations/runs/{run_id}/cancel` | Cancel Run |
| `GET` | `/api/v1/evaluations/compare` | Compare Runs |
| `GET` | `/api/v1/experiments/configs` | List Configs |
| `POST` | `/api/v1/experiments/configs` | Save Config |
| `DELETE` | `/api/v1/experiments/configs/{cfg_id}` | Delete Config |
| `GET` | `/api/v1/experiments` | List Experiments |
| `POST` | `/api/v1/experiments` | Create Experiment |
| `GET` | `/api/v1/experiments/{exp_id}` | Get Experiment |
| `DELETE` | `/api/v1/experiments/{exp_id}` | Delete Experiment |

## intelligence

| Method | Path | Summary |
| --- | --- | --- |
| `GET` | `/api/v1/intelligence/templates` | Templates |
| `POST` | `/api/v1/intelligence/runs` | Create Run |
| `GET` | `/api/v1/intelligence/runs` | List Runs |
| `GET` | `/api/v1/intelligence/runs/{run_id}` | Get Run |
| `DELETE` | `/api/v1/intelligence/runs/{run_id}` | Delete Run |
| `POST` | `/api/v1/intelligence/runs/{run_id}/approve` | Approve |
| `POST` | `/api/v1/intelligence/runs/{run_id}/cancel` | Cancel |
| `GET` | `/api/v1/intelligence/runs/{run_id}/events` | Run Events |

## knowledge-bases

| Method | Path | Summary |
| --- | --- | --- |
| `GET` | `/api/v1/knowledge-bases/embedding-models` | Embedding Models |
| `GET` | `/api/v1/knowledge-bases` | List Kbs |
| `POST` | `/api/v1/knowledge-bases` | Create Kb |
| `GET` | `/api/v1/knowledge-bases/{kb_id}` | Get Kb |
| `PATCH` | `/api/v1/knowledge-bases/{kb_id}` | Update Kb |
| `DELETE` | `/api/v1/knowledge-bases/{kb_id}` | Delete Kb |
| `POST` | `/api/v1/knowledge-bases/{kb_id}/reindex` | Reindex Kb |
| `POST` | `/api/v1/knowledge-bases/{kb_id}/embedding-model` | Change Embedding Model |

## reports

| Method | Path | Summary |
| --- | --- | --- |
| `GET` | `/api/v1/reports/templates` | Templates |
| `GET` | `/api/v1/reports` | List Reports |
| `POST` | `/api/v1/reports` | Create Report |
| `GET` | `/api/v1/reports/{report_id}` | Get Report |
| `PATCH` | `/api/v1/reports/{report_id}` | Update Report |
| `DELETE` | `/api/v1/reports/{report_id}` | Delete Report |
| `POST` | `/api/v1/reports/{report_id}/regenerate` | Regenerate |
| `POST` | `/api/v1/reports/{report_id}/sections` | Add Section |
| `PATCH` | `/api/v1/reports/{report_id}/sections/{section_id}` | Edit Section |
| `DELETE` | `/api/v1/reports/{report_id}/sections/{section_id}` | Delete Section |
| `POST` | `/api/v1/reports/{report_id}/sections/{section_id}/regenerate` | Regenerate Section |
| `GET` | `/api/v1/reports/{report_id}/export` | Export |

## search

| Method | Path | Summary |
| --- | --- | --- |
| `POST` | `/api/v1/search` | Search |
| `POST` | `/api/v1/retrieval/test` | Retrieval Test |
| `GET` | `/api/v1/retrieval/executions` | List Executions |
| `GET` | `/api/v1/retrieval/executions/{exec_id}` | Get Execution |

## system

| Method | Path | Summary |
| --- | --- | --- |
| `GET` | `/api/v1/health/live` | Live |
| `GET` | `/api/v1/health/ready` | Ready |
| `GET` | `/api/v1/settings/capabilities` | Capabilities |

## workspaces

| Method | Path | Summary |
| --- | --- | --- |
| `GET` | `/api/v1/workspaces` | List Workspaces |
| `POST` | `/api/v1/workspaces` | Create Workspace |
| `GET` | `/api/v1/workspaces/{workspace_id}` | Get Workspace |
| `PATCH` | `/api/v1/workspaces/{workspace_id}` | Update Workspace |
| `DELETE` | `/api/v1/workspaces/{workspace_id}` | Delete Workspace |
| `GET` | `/api/v1/workspaces/{workspace_id}/members` | List Members |
| `POST` | `/api/v1/workspaces/{workspace_id}/members` | Add Member |
| `PATCH` | `/api/v1/workspaces/{workspace_id}/members/{user_id}` | Update Member |
| `DELETE` | `/api/v1/workspaces/{workspace_id}/members/{user_id}` | Remove Member |
| `GET` | `/api/v1/workspaces/{workspace_id}/audit-logs` | Audit Logs |
| `GET` | `/api/v1/workspaces/{workspace_id}/export` | Export Workspace |
