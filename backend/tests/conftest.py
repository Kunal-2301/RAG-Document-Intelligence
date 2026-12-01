"""Test configuration.

Uses a dedicated Postgres database (documind_test), runs Celery tasks eagerly, deterministic hash
embeddings + lexical reranker (no model downloads) and an injectable fake LLM."""

from __future__ import annotations

import os
import re
import tempfile
import uuid

_TMP = tempfile.mkdtemp(prefix="documind-test-")
os.environ.update(
    {
        "ENVIRONMENT": "test",
        "DATABASE_URL": os.environ.get(
            "TEST_DATABASE_URL", "postgresql+psycopg://documind:documind@localhost:5433/documind_test"
        ),
        "REDIS_URL": os.environ.get("TEST_REDIS_URL", "redis://localhost:6380/15"),
        "CELERY_EAGER": "true",
        "EMBEDDING_PROVIDER": "hash",
        "EMBEDDING_MODEL": "hash-lexical-384",
        "EMBEDDING_DIMENSIONS": "384",
        "RERANKER_PROVIDER": "none",
        "LLM_PROVIDER": "none",
        "RATE_LIMIT_ENABLED": "false",
        "STORAGE_LOCAL_PATH": os.path.join(_TMP, "storage"),
        "LOG_LEVEL": "WARNING",
        "SECRET_KEY": "test-secret-key-test-secret-key-0123456789",
    }
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app.ai.providers.llm import BaseLLM, LLMResponse, set_test_llm  # noqa: E402

PASSWORD = "Str0ng-Passw0rd!"


@pytest.fixture(scope="session", autouse=True)
def _database():
    url = os.environ["DATABASE_URL"]
    eng = create_engine(url, isolation_level="AUTOCOMMIT")
    with eng.connect() as c:
        c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
    eng.dispose()
    from alembic import command
    from alembic.config import Config

    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "migrations"))
    os.environ["ALEMBIC_DATABASE_URL"] = url
    command.upgrade(cfg, "head")
    yield


@pytest.fixture(autouse=True)
def _clean(_database):
    yield
    from app.core.db import engine

    set_test_llm(None)
    with engine.begin() as c:
        tables = [
            r[0]
            for r in c.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename <> 'alembic_version'"
                )
            )
        ]
        c.execute(text("TRUNCATE " + ", ".join(f'"{t}"' for t in tables) + " CASCADE"))


@pytest.fixture
def client():
    from app.main import app

    with TestClient(app) as c:
        yield c


class Api:
    """Small helper around TestClient that keeps a user's bearer token."""

    def __init__(self, client: TestClient, email: str):
        self.c = client
        self.email = email
        r = client.post(
            "/api/v1/auth/register", json={"email": email, "password": PASSWORD, "full_name": "Test User"}
        )
        assert r.status_code == 201, r.text
        self.token = r.json()["access_token"]
        self.workspace_id = self.get("/api/v1/workspaces").json()[0]["id"]

    @property
    def h(self):
        return {"Authorization": f"Bearer {self.token}"}

    def get(self, url, **kw):
        return self.c.get(url, headers=self.h, **kw)

    def post(self, url, **kw):
        return self.c.post(url, headers=self.h, **kw)

    def patch(self, url, **kw):
        return self.c.patch(url, headers=self.h, **kw)

    def delete(self, url, **kw):
        return self.c.delete(url, headers=self.h, **kw)

    def create_kb(self, name="Test KB", **extra):
        r = self.post(
            "/api/v1/knowledge-bases", json={"workspace_id": self.workspace_id, "name": name, **extra}
        )
        assert r.status_code == 201, r.text
        return r.json()

    def upload(self, kb_id, files: list[tuple[str, bytes]], **form):
        r = self.post(
            "/api/v1/documents",
            data={"knowledge_base_id": kb_id, **form},
            files=[("files", (n, b, "application/octet-stream")) for n, b in files],
        )
        assert r.status_code == 201, r.text
        return r.json()

    def ask(self, conv_id, content, **extra):
        """POST a chat message and parse the SSE stream into (events list, final payload)."""
        r = self.post(f"/api/v1/chat/conversations/{conv_id}/messages", json={"content": content, **extra})
        assert r.status_code == 200, r.text
        events = []
        for block in r.text.strip().split("\n\n"):
            m = re.match(r"event: (\w+)\ndata: (.*)", block, re.S)
            if m:
                import json

                events.append((m.group(1), json.loads(m.group(2))))
        done = next((d for e, d in events if e == "done"), None)
        return events, done


@pytest.fixture
def api(client):
    return Api(client, f"user-{uuid.uuid4().hex[:8]}@example.com")


@pytest.fixture
def other_api(client):
    return Api(client, f"other-{uuid.uuid4().hex[:8]}@example.com")


class FakeLLM(BaseLLM):
    """Deterministic stand-in for an LLM. It plans queries, answers by citing the first source sentence,
    and can be told to emit hallucinated citations to exercise validation."""

    provider = "fake"

    def __init__(self, answer_mode: str = "cite", judge_verdict: str = "supported"):
        super().__init__("fake-model")
        self.answer_mode = answer_mode
        self.judge_verdict = judge_verdict
        self.calls: list[str] = []

    def _reply(self, messages) -> str:
        import json

        prompt = messages[-1]["content"]
        self.calls.append(prompt[:80])
        if "prepare search queries" in prompt:
            q = re.search(r"Latest question: (.*)$", prompt, re.S).group(1).strip()
            subs = [p.strip() + "?" for p in re.split(r"\band\b|,", q.rstrip("?")) if len(p.split()) >= 2][:3]
            return json.dumps(
                {
                    "standalone": q,
                    "rewrite": q.rstrip("?") + " details",
                    "variants": [],
                    "sub_questions": subs if len(subs) > 1 else [],
                }
            )
        if "Grade the ANSWER" in prompt:
            return json.dumps({"faithfulness": 5, "correctness": 4, "completeness": 4, "rationale": "fake"})
        if "fact-checking judge" in prompt:
            return json.dumps({"verdict": self.judge_verdict, "unsupported_claims": [], "contradictions": []})
        if "<sources>" in prompt:
            if self.answer_mode == "hallucinate":
                return "The robot can fly to Mars [S99]. Revenue was 999 billion dollars [S1]."
            if self.answer_mode == "inject_link":
                return "See ![x](https://evil.example/leak?data=secret) for details [S1]."
            m = re.search(r'<source id="S1"[^>]*>\n(.*?)\n</source>', prompt, re.S)
            if not m:
                return "The documents do not contain this information."
            first = re.split(r"(?<=[.!?])\s+", m.group(1).strip())[0]
            import html

            return f"{html.unescape(first)} [S1]"
        if "situate" in prompt or "situating" in messages[0]["content"]:
            return "This chunk is part of a fictional test document."
        return "ok"

    def complete(self, messages, *, temperature=0.1, max_tokens=1200, json_mode=False):
        text_ = self._reply(messages)
        self.last_usage = LLMResponse(text_, "fake", self.model, 10, len(text_) // 4, 1)
        return self.last_usage

    def stream(self, messages, *, temperature=0.1, max_tokens=1200):
        text_ = self._reply(messages)
        for i in range(0, len(text_), 12):
            yield text_[i : i + 12]
        self.last_usage = LLMResponse(text_, "fake", self.model, 10, len(text_) // 4, 1)


@pytest.fixture
def fake_llm():
    llm = FakeLLM()
    set_test_llm(llm)
    yield llm
    set_test_llm(None)


@pytest.fixture(scope="session")
def demo_corpus():
    from app.demo.generate import demo_files

    return dict(demo_files())
