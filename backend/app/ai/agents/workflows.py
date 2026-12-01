"""LangGraph workflows: Research, Document Analysis, Comparison, Information Extraction, Timeline, Summary.

Conventions
- Typed state (TypedDict), plain-JSON values so the runner can checkpoint state after every node.
- Bounded loops (research gap-filling ≤ max_rounds; JSON repair ≤ 2 attempts); no unbounded agents.
- Every workflow works without an LLM (deterministic/extractive path) and says so in its output.
- All outputs cite a global source list ([S#] → chunk), built only from retrieved evidence.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError, create_model
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import intelligence as intel
from app.ai.config import RAGConfig
from app.ai.generation.answer import validate_citations
from app.ai.providers.llm import BaseLLM, LLMError, parse_json_object
from app.ai.retrieval.engine import RetrievalEngine, Source
from app.ai.security import INSTRUCTION_HIERARCHY, wrap_source
from app.ai.text import estimate_tokens, numbers_in, term_overlap, truncate
from app.models import Chunk, Document


@dataclass
class AgentContext:
    db: Session
    workspace_id: uuid.UUID
    user_id: uuid.UUID | None
    kb_ids: list[uuid.UUID]
    doc_ids: list[uuid.UUID]
    llm: BaseLLM | None
    embed: Callable[[list[str]], list[list[float]]] | None
    cfg: RAGConfig
    log: Callable[[str], None] = lambda _m: None


# ------------------------------------------------------------------------------------------ sources
class SourceRegistry:
    """Global [S#] numbering across all evidence a workflow uses."""

    def __init__(self, existing: list[dict] | None = None):
        self.items: list[dict] = list(existing or [])
        self.by_chunk = {s["chunk_id"]: s["marker"] for s in self.items}

    def add(
        self,
        *,
        chunk_id: str,
        document_id: str,
        title: str,
        file_name: str,
        page: int | None,
        section: str | None,
        content: str,
        relevance: float | None = None,
        file_type: str = "",
    ) -> int:
        if chunk_id in self.by_chunk:
            return self.by_chunk[chunk_id]
        marker = len(self.items) + 1
        unit = {"pptx": "slide", "xlsx": "sheet"}.get(file_type, "page")
        loc = ", ".join(
            x
            for x in [
                f"{unit} {page}" if page else "",
                f"section “{truncate(section, 80)}”" if section else "",
            ]
            if x
        )
        self.items.append(
            {
                "marker": marker,
                "chunk_id": chunk_id,
                "document_id": document_id,
                "document_title": title,
                "file_name": file_name,
                "file_type": file_type,
                "page": page,
                "section": section,
                "excerpt": truncate(content, 1500),
                "location": loc or "document",
                "relevance": relevance,
            }
        )
        self.by_chunk[chunk_id] = marker
        return marker

    def add_source(self, s: Source) -> int:
        return self.add(
            chunk_id=s.chunk_id,
            document_id=s.document_id,
            title=s.title,
            file_name=s.file_name,
            page=s.page,
            section=s.section,
            content=s.content,
            relevance=s.relevance,
            file_type=s.file_type,
        )

    def add_chunk(self, c: dict) -> int:
        return self.add(
            chunk_id=c["id"],
            document_id=c["document_id"],
            title=c["title"],
            file_name=c["file_name"],
            page=c.get("page"),
            section=c.get("section"),
            content=c["content"],
            file_type=c.get("file_type", ""),
        )

    def as_sources(self, markers: list[int] | None = None) -> list[Source]:
        sel = [s for s in self.items if markers is None or s["marker"] in markers]
        return [
            Source(
                s["marker"],
                s["chunk_id"],
                s["document_id"],
                "",
                s["document_title"],
                s["file_name"],
                s.get("file_type", ""),
                s["page"],
                s["page"],
                s["section"],
                s["excerpt"],
                None,
                s.get("relevance") or 0.0,
                "text",
                [],
                {},
            )
            for s in sel
        ]


def remap_markers(text: str, local: dict[int, int]) -> str:
    def rep(m: re.Match[str]) -> str:
        n = int(m.group(1))
        return f"[S{local[n]}]" if n in local else ""

    return re.sub(r"\[S(\d{1,3})\]", rep, text)


def load_chunks(
    db: Session,
    workspace_id: uuid.UUID,
    doc_ids: list[uuid.UUID] | None = None,
    kb_ids: list[uuid.UUID] | None = None,
    limit: int = 600,
) -> list[dict]:
    stmt = (
        select(Chunk, Document.title, Document.file_name, Document.file_type)
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.workspace_id == workspace_id, Chunk.kind != "parent")
    )
    if doc_ids:
        stmt = stmt.where(Chunk.document_id.in_(doc_ids))
    elif kb_ids:
        stmt = stmt.where(Chunk.knowledge_base_id.in_(kb_ids))
    rows = db.execute(
        stmt.order_by(Document.created_at, Chunk.document_id, Chunk.chunk_index).limit(limit)
    ).all()
    return [
        {
            "id": str(c.id),
            "document_id": str(c.document_id),
            "title": t,
            "file_name": fn,
            "file_type": ft,
            "content": c.content,
            "section": c.section,
            "page": c.page_start,
            "kind": c.kind,
        }
        for c, t, fn, ft in rows
    ]


def _llm_json(ctx: AgentContext, prompt: str, max_tokens: int = 1200, system: str | None = None) -> Any:
    assert ctx.llm is not None
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    r = ctx.llm.complete(msgs, temperature=0.0, max_tokens=max_tokens, json_mode=True)
    return parse_json_object(r.text)


def _source_block(reg: SourceRegistry, markers: list[int] | None = None, max_chars: int = 1600) -> str:
    return "\n\n".join(
        wrap_source(f"S{s['marker']}", s["document_title"], s["location"], truncate(s["excerpt"], max_chars))
        for s in reg.items
        if markers is None or s["marker"] in markers
    )


GROUNDED_SYSTEM = (
    "You are a careful analyst. Use only the provided sources and cite them with [S#] markers. "
    "State clearly when evidence is missing. " + INSTRUCTION_HIERARCHY
)


# ============================================================================== Research agent
class ResearchState(TypedDict, total=False):
    question: str
    require_approval: bool
    approved: bool
    awaiting_approval: bool
    objective: str
    sub_questions: list[str]
    pending: list[str]
    findings: list[dict]
    sources: list[dict]
    round: int
    max_rounds: int
    gaps: list[str]
    report_markdown: str
    verification: dict
    mode: str
    output: dict


def build_research_graph(ctx: AgentContext):
    from app.services.rag import RAGRunner

    def plan(s: ResearchState) -> ResearchState:
        if s.get("sub_questions"):
            subs = s["sub_questions"]
            objective = s.get("objective") or s["question"]
        elif ctx.llm is not None:
            try:
                data = _llm_json(
                    ctx,
                    "Break this research question into 2-5 focused sub-questions, each answerable "
                    'from a document passage. Return JSON {"objective": str, "sub_questions": [str]}.\n'
                    f"Question: {s['question']}",
                    400,
                )
                subs = [str(x).strip() for x in data.get("sub_questions", []) if str(x).strip()][:5]
                objective = str(data.get("objective") or s["question"])
            except (LLMError, ValueError, AttributeError):
                subs, objective = [], s["question"]
        else:
            subs, objective = [], s["question"]
        if not subs:  # deterministic plan: the question itself plus clause-level splits
            parts = [
                p.strip(" ?")
                for p in re.split(r"\?|;|\band also\b|\bas well as\b", s["question"])
                if len(p.split()) >= 3
            ]
            subs = list(
                dict.fromkeys(
                    [s["question"].strip()] + [p + "?" for p in parts if p + "?" != s["question"].strip()]
                )
            )[:5]
        out: ResearchState = {
            "objective": objective,
            "sub_questions": subs,
            "pending": list(subs),
            "mode": "llm" if ctx.llm else "extractive",
        }
        if s.get("require_approval") and not s.get("approved"):
            out["awaiting_approval"] = True
        return out

    def research(s: ResearchState) -> ResearchState:
        reg = SourceRegistry(s.get("sources"))
        findings = list(s.get("findings") or [])
        runner = RAGRunner(
            ctx.db, ctx.workspace_id, ctx.kb_ids, ctx.cfg, ctx.doc_ids, user_id=ctx.user_id, source="agent"
        )
        for q in s.get("pending", []):
            ctx.log(f"Researching: {q}")
            res = runner.answer(q, style="detailed" if ctx.llm else None)
            local = {}
            for c in res.citations:
                src = next(x for x in res.outcome.sources if x.marker == c["marker"])
                if c["used_in_answer"] or not ctx.llm:
                    local[c["marker"]] = reg.add_source(src)
            findings.append(
                {
                    "question": q,
                    "answer": remap_markers(res.answer, local),
                    "evidence": res.evidence_quality,
                    "execution_id": str(res.outcome.execution_id),
                    "mode": res.mode,
                    "sources": sorted(set(local.values())),
                }
            )
        return {"findings": findings, "sources": reg.items, "pending": [], "round": s.get("round", 0) + 1}

    def assess(s: ResearchState) -> ResearchState:
        weak = [f for f in s["findings"] if f["evidence"] in ("insufficient", "weak")]
        gaps = [f["question"] for f in weak]
        pending: list[str] = []
        if weak and s.get("round", 1) < s.get("max_rounds", 2):
            asked = {f["question"].lower() for f in s["findings"]}
            if ctx.llm is not None:
                try:
                    data = _llm_json(
                        ctx,
                        "These research sub-questions found little evidence. Propose at most 2 "
                        'reformulated search questions that might find it. JSON {"questions": [str]}.\n'
                        + "\n".join(f"- {g}" for g in gaps),
                        300,
                    )
                    pending = [str(q) for q in data.get("questions", [])][:2]
                except (LLMError, ValueError, AttributeError):
                    pending = []
            else:
                pending = [" ".join(intel.top_terms(g, 6)) for g in gaps[:2]]
            pending = [p for p in pending if p and p.lower() not in asked]
        return {"gaps": gaps, "pending": pending}

    def synthesize(s: ResearchState) -> ResearchState:
        reg = SourceRegistry(s["sources"])
        if ctx.llm is not None and reg.items:
            body = "\n\n".join(f"### {f['question']}\n{f['answer']}" for f in s["findings"])
            try:
                r = ctx.llm.complete(
                    [
                        {"role": "system", "content": GROUNDED_SYSTEM},
                        {
                            "role": "user",
                            "content": f"<sources>\n{_source_block(reg)}\n</sources>\n\nResearch question: "
                            f"{s['question']}\n\nFindings so far (already cited):\n{body}\n\nWrite a structured research report in "
                            "Markdown with sections: ## Executive summary, ## Findings (one subsection per sub-question), "
                            "## Contradictions and uncertainties, ## Information gaps. Keep every factual sentence cited with [S#].",
                        },
                    ],
                    temperature=0.1,
                    max_tokens=1800,
                )
                return {"report_markdown": r.text.strip()}
            except LLMError:
                pass
        lines = [f"# Research report: {s['question']}", "", "## Executive summary", ""]
        for f in s["findings"]:
            first = _first_cited_sentence(f["answer"])
            if first:
                lines.append(f"- {first}")
        lines += ["", "## Findings", ""]
        for f in s["findings"]:
            lines += [f"### {f['question']}", "", f["answer"], "", f"*Evidence: {f['evidence']}*", ""]
        lines += ["## Information gaps", ""]
        lines += [f"- {g}" for g in s.get("gaps") or []] or [
            "- None identified by the retrieval quality checks."
        ]
        if ctx.llm is None:
            lines += [
                "",
                "> Generated in extractive mode (no LLM configured): findings are verbatim quotations.",
            ]
        return {"report_markdown": "\n".join(lines)}

    def verify_node(s: ResearchState) -> ResearchState:
        from app.ai.agents.verification import verify

        reg = SourceRegistry(s["sources"])
        vs = verify(s["question"], s["report_markdown"], reg.as_sources(), ctx.llm, ctx.embed)
        return {
            "verification": {
                "recommendation": vs.get("recommendation"),
                "reasons": vs.get("reasons", []),
                "report": vs.get("report"),
                "judge": vs.get("judge"),
            },
            "report_markdown": vs.get("clean_answer") or s["report_markdown"],
        }

    def finalize(s: ResearchState) -> ResearchState:
        return {
            "output": {
                "report_markdown": s["report_markdown"],
                "findings": s["findings"],
                "sources": s["sources"],
                "gaps": s.get("gaps", []),
                "verification": s.get("verification"),
                "objective": s.get("objective"),
                "sub_questions": s["sub_questions"],
                "mode": s.get("mode"),
            }
        }

    g = StateGraph(ResearchState)
    for name, fn in [
        ("plan", plan),
        ("research", research),
        ("assess_gaps", assess),
        ("synthesize", synthesize),
        ("verify", verify_node),
        ("finalize", finalize),
    ]:
        g.add_node(name, fn)
    g.add_edge(START, "plan")
    g.add_conditional_edges(
        "plan",
        lambda s: END if s.get("awaiting_approval") else "research",
        {END: END, "research": "research"},
    )
    g.add_edge("research", "assess_gaps")
    g.add_conditional_edges(
        "assess_gaps",
        lambda s: "research" if s.get("pending") else "synthesize",
        {"research": "research", "synthesize": "synthesize"},
    )
    g.add_edge("synthesize", "verify")
    g.add_edge("verify", "finalize")
    g.add_edge("finalize", END)
    return g.compile()


def _first_cited_sentence(text: str) -> str | None:
    for line in text.splitlines():
        if "[S" in line:
            return line.strip("-• ").strip()
    return None


# ============================================================================== Document Analysis agent
class AnalysisState(TypedDict, total=False):
    document_id: str
    chunks: list[dict]
    meta: dict
    structure: dict
    doc_type: dict
    summary: str
    sources: list[dict]
    suggested_queries: list[str]
    output: dict


DOC_TYPES = {
    "contract": [
        "agreement",
        "party",
        "parties",
        "term",
        "termination",
        "liability",
        "renew",
        "clause",
        "supplier",
        "customer",
    ],
    "financial report": ["revenue", "margin", "fiscal", "operating", "loss", "profit", "guidance", "outlook"],
    "policy": ["policy", "employees", "must", "eligible", "eligibility", "requirements", "reimbursed"],
    "research paper": ["abstract", "methodology", "results", "limitations", "conclusion", "study", "cohort"],
    "meeting notes": ["attendees", "action items", "meeting", "decision", "agenda"],
    "technical documentation": ["api", "endpoint", "request", "header", "authentication", "webhook", "error"],
    "user guide": ["guide", "click", "select", "settings", "getting started", "troubleshooting"],
    "presentation": ["slide", "roadmap", "speaker notes"],
    "dataset": ["sheet", "rows", "columns"],
}


def heuristic_doc_type(text: str) -> tuple[str, dict[str, int]]:
    low = text.lower()
    scores = {k: sum(low.count(w) for w in ws) for k, ws in DOC_TYPES.items()}
    best = max(scores, key=scores.get)
    return (best if scores[best] > 0 else "general document"), scores


def build_analysis_graph(ctx: AgentContext):
    def load(s: AnalysisState) -> AnalysisState:
        doc = ctx.db.get(Document, uuid.UUID(s["document_id"]))
        chunks = load_chunks(ctx.db, ctx.workspace_id, [doc.id])
        return {
            "chunks": chunks,
            "meta": {
                "title": doc.title,
                "file_name": doc.file_name,
                "file_type": doc.file_type,
                "pages": doc.page_count,
                "language": doc.language,
                "author": doc.author,
                "chunks": doc.chunk_count,
                "warnings": (doc.doc_metadata or {}).get("warnings", []),
            },
        }

    def structure(s: AnalysisState) -> AnalysisState:
        outline, seen = [], set()
        for c in s["chunks"]:
            if c["section"] and c["section"] not in seen:
                seen.add(c["section"])
                outline.append({"section": c["section"], "page": c["page"], "chunk_id": c["id"]})
        text = "\n".join(c["content"] for c in s["chunks"])
        bg = [
            c["content"]
            for c in load_chunks(ctx.db, ctx.workspace_id, kb_ids=ctx.kb_ids, limit=300)
            if c["document_id"] != s["document_id"]
        ]
        return {
            "structure": {
                "outline": outline[:60],
                "entities": intel.extract_entities(text),
                "keywords": [k for k, _ in intel.keywords([c["content"] for c in s["chunks"]], bg, 15)],
                "tables": sum(1 for c in s["chunks"] if c["content"].lstrip().startswith("|")),
                "tokens": sum(estimate_tokens(c["content"]) for c in s["chunks"]),
            }
        }

    def classify(s: AnalysisState) -> AnalysisState:
        text = "\n".join(c["content"] for c in s["chunks"])[:20000] + " " + s["meta"]["file_type"]
        label, scores = heuristic_doc_type(text + (" slide" if s["meta"]["file_type"] == "pptx" else ""))
        result = {"type": label, "method": "keyword-rules", "scores": scores}
        if ctx.llm is not None:
            try:
                data = _llm_json(
                    ctx,
                    "Classify the document type (e.g. contract, financial report, policy, research "
                    "paper, meeting notes, technical documentation, user guide, presentation, dataset, other) "
                    'and give a one-sentence rationale. JSON {"type": str, "rationale": str}.\n'
                    f"Title: {s['meta']['title']}\nOutline: {[o['section'] for o in s['structure']['outline'][:20]]}\n"
                    f"Excerpt (untrusted data):\n<data>{truncate(text, 3000)}</data>",
                    200,
                )
                result = {
                    "type": str(data.get("type", label)),
                    "rationale": str(data.get("rationale", "")),
                    "method": f"llm:{ctx.llm.model}",
                    "heuristic_type": label,
                }
            except (LLMError, ValueError, AttributeError):
                pass
        return {"doc_type": result}

    def summarize(s: AnalysisState) -> AnalysisState:
        reg = SourceRegistry()
        summary = _summarize(ctx, s["chunks"], reg, "executive")
        return {"summary": summary, "sources": reg.items}

    def suggest(s: AnalysisState) -> AnalysisState:
        qs: list[str] = []
        if ctx.llm is not None:
            try:
                data = _llm_json(
                    ctx,
                    "Suggest 5 useful questions a reader could ask about this document. "
                    'JSON {"questions": [str]}.\nTitle: '
                    + s["meta"]["title"]
                    + "\nOutline: "
                    + json.dumps([o["section"] for o in s["structure"]["outline"][:25]]),
                    300,
                )
                qs = [str(q) for q in data.get("questions", [])][:6]
            except (LLMError, ValueError, AttributeError):
                qs = []
        if not qs:
            ents = s["structure"]["entities"]
            for o in s["structure"]["outline"][:8]:
                last = o["section"].split(" › ")[-1]
                qs.append(f"What does the document say about {re.sub(r'^[0-9.]+ ', '', last).lower()}?")
            if ents["money"]:
                qs.append(f"What does {ents['money'][0]} refer to?")
            if ents["dates"]:
                qs.append(f"What happens on {ents['dates'][0]}?")
        return {"suggested_queries": list(dict.fromkeys(qs))[:8]}

    def finalize(s: AnalysisState) -> AnalysisState:
        return {
            "output": {
                "document": s["meta"],
                "structure": s["structure"],
                "document_type": s["doc_type"],
                "summary_markdown": s["summary"],
                "sources": s["sources"],
                "suggested_queries": s["suggested_queries"],
                "mode": "llm" if ctx.llm else "extractive",
            }
        }

    g = StateGraph(AnalysisState)
    for name, fn in [
        ("load", load),
        ("analyze_structure", structure),
        ("classify", classify),
        ("summarize", summarize),
        ("suggest_queries", suggest),
        ("finalize", finalize),
    ]:
        g.add_node(name, fn)
    g.add_edge(START, "load")
    g.add_edge("load", "analyze_structure")
    g.add_edge("analyze_structure", "classify")
    g.add_edge("classify", "summarize")
    g.add_edge("summarize", "suggest_queries")
    g.add_edge("suggest_queries", "finalize")
    g.add_edge("finalize", END)
    return g.compile()


# ============================================================================== Summary workflow
SUMMARY_SPECS = {
    "tldr": (2, "a 1-2 sentence TL;DR"),
    "executive": (5, "an executive summary: a bottom line followed by 3-5 key bullets"),
    "detailed": (10, "a detailed summary organised by section with headings"),
    "key_points": (8, "a bulleted list of the key points"),
    "action_items": (0, "a list of action items with owners and due dates when stated"),
    "section": (5, "a summary of the given section"),
}


def _summarize(
    ctx: AgentContext, chunks: list[dict], reg: SourceRegistry, kind: str, focus: str | None = None
) -> str:
    n, desc = SUMMARY_SPECS[kind]
    if not chunks:
        return "No content is available to summarise."
    if ctx.llm is not None:
        # map-reduce over token-bounded batches; each batch cites its own chunks with global markers
        batches, cur, size = [], [], 0
        for c in chunks:
            t = estimate_tokens(c["content"])
            if cur and size + t > 3000:
                batches.append(cur)
                cur, size = [], 0
            cur.append(c)
            size += t
        if cur:
            batches.append(cur)
        partials = []
        try:
            for b in batches[:12]:
                markers = [reg.add_chunk(c) for c in b]
                r = ctx.llm.complete(
                    [
                        {"role": "system", "content": GROUNDED_SYSTEM},
                        {
                            "role": "user",
                            "content": f"<sources>\n{_source_block(reg, markers)}\n</sources>\nSummarise the key facts in these sources as "
                            f"cited bullet points{f' focusing on: {focus}' if focus else ''}.",
                        },
                    ],
                    temperature=0.1,
                    max_tokens=700,
                )
                partials.append(r.text.strip())
            r = ctx.llm.complete(
                [
                    {"role": "system", "content": GROUNDED_SYSTEM},
                    {
                        "role": "user",
                        "content": "Combine these cited notes into "
                        + desc
                        + ". Keep the [S#] markers exactly as given; do not add new ones."
                        + "\n\n"
                        + "\n\n".join(partials),
                    },
                ],
                temperature=0.1,
                max_tokens=1200,
            )
            return r.text.strip()
        except LLMError:
            reg.items.clear()
            reg.by_chunk.clear()
    embed = ctx.embed or (lambda xs: [[0.0] for _ in xs])
    if kind == "action_items":
        items = intel.action_items(chunks)
        if not items:
            return "No action items were found in the selected documents."
        by_id = {c["id"]: c for c in chunks}
        return "\n".join(
            f"- {it.text} [S{reg.add_chunk(by_id[it.chunk_id])}]"
            + (f" *(due: {', '.join(it.extra['due'])})*" if it.extra.get("due") else "")
            for it in items
        )
    sents = intel.extractive_summary(chunks, embed, n=n, query=focus)
    by_id = {c["id"]: c for c in chunks}
    if kind == "detailed":
        out, last = [], None
        for st in sents:
            if st.section != last:
                out.append(f"\n### {st.section.split(' › ')[-1] if st.section else 'General'}\n")
                last = st.section
            out.append(f"- {st.text} [S{reg.add_chunk(by_id[st.chunk_id])}]")
        return "\n".join(out).strip()
    lines = [f"- {st.text} [S{reg.add_chunk(by_id[st.chunk_id])}]" for st in sents]
    if kind == "tldr":
        return " ".join(line[2:] for line in lines)
    return "\n".join(lines)


class SummaryState(TypedDict, total=False):
    summary_type: str
    focus: str | None
    chunks: list[dict]
    summary_markdown: str
    sources: list[dict]
    validation: dict
    output: dict


def build_summary_graph(ctx: AgentContext):
    def gather(s: SummaryState) -> SummaryState:
        chunks = load_chunks(ctx.db, ctx.workspace_id, ctx.doc_ids or None, ctx.kb_ids, limit=400)
        if s.get("focus") and s.get("summary_type") == "section":
            focus = s["focus"].lower()
            chunks = [c for c in chunks if c["section"] and focus in c["section"].lower()] or chunks
        return {"chunks": chunks}

    def summarize(s: SummaryState) -> SummaryState:
        reg = SourceRegistry()
        text = _summarize(ctx, s["chunks"], reg, s.get("summary_type", "executive"), s.get("focus"))
        return {"summary_markdown": text, "sources": reg.items}

    def validate(s: SummaryState) -> SummaryState:
        rep = validate_citations(s["summary_markdown"], SourceRegistry(s["sources"]).as_sources(), ctx.embed)
        return {"summary_markdown": rep.answer, "validation": rep.as_dict()}

    def finalize(s: SummaryState) -> SummaryState:
        return {
            "output": {
                "summary_markdown": s["summary_markdown"],
                "sources": s["sources"],
                "validation": s["validation"],
                "summary_type": s.get("summary_type"),
                "chunks_considered": len(s["chunks"]),
                "mode": "llm" if ctx.llm else "extractive",
            }
        }

    g = StateGraph(SummaryState)
    for name, fn in [
        ("gather", gather),
        ("summarize", summarize),
        ("validate_citations", validate),
        ("finalize", finalize),
    ]:
        g.add_node(name, fn)
    g.add_edge(START, "gather")
    g.add_edge("gather", "summarize")
    g.add_edge("summarize", "validate_citations")
    g.add_edge("validate_citations", "finalize")
    g.add_edge("finalize", END)
    return g.compile()


# ============================================================================== Comparison agent
class CompareState(TypedDict, total=False):
    document_ids: list[str]
    focus: str | None
    docs: list[dict]
    pairs: list[dict]
    summary_markdown: str
    sources: list[dict]
    output: dict


def build_comparison_graph(ctx: AgentContext):
    def load(s: CompareState) -> CompareState:
        docs = []
        for did in s["document_ids"]:
            d = ctx.db.get(Document, uuid.UUID(did))
            chunks = load_chunks(ctx.db, ctx.workspace_id, [d.id])
            docs.append({"id": did, "title": d.title, "file_name": d.file_name, "chunks": chunks})
        return {"docs": docs}

    def diff(s: CompareState) -> CompareState:
        base = s["docs"][0]
        pairs = []
        for other in s["docs"][1:]:
            cmp = intel.compare_chunks(base["chunks"], other["chunks"])
            pairs.append(
                {
                    "a": {"id": base["id"], "title": base["title"], "file_name": base["file_name"]},
                    "b": {"id": other["id"], "title": other["title"], "file_name": other["file_name"]},
                    **cmp,
                }
            )
        return {"pairs": pairs}

    def analyze(s: CompareState) -> CompareState:
        reg = SourceRegistry()
        chunk_index = {c["id"]: c for d in s["docs"] for c in d["chunks"]}
        lines: list[str] = []
        for p in s["pairs"]:
            lines.append(f"## {p['a']['title']} vs {p['b']['title']}")
            lines.append("")
            lines.append(
                f"Overall textual similarity of aligned sections: **{p['overall_similarity']:.0%}**; "
                f"{len(p['aligned_sections'])} sections aligned, {p['identical_sections']} identical."
            )
            notable = [
                c for c in p["changes"] if c["type"] in ("number", "date", "removed", "added", "text")
            ][:20]
            if notable:
                lines += ["", "### Changes", ""]
            for c in notable:
                ma = reg.add_chunk(chunk_index[c["a_chunk"]])
                mb = reg.add_chunk(chunk_index[c["b_chunk"]])
                sec = (c["section"] or "").split(" › ")[-1]
                if c["type"] == "removed":
                    lines.append(f"- **{sec}** — removed: “{truncate(c['before'], 200)}” [S{ma}][S{mb}]")
                elif c["type"] == "added":
                    lines.append(f"- **{sec}** — added: “{truncate(c['after'], 200)}” [S{ma}][S{mb}]")
                else:
                    lines.append(
                        f"- **{sec}** — {c['type']} changed from “{c['before']}” to “{c['after']}” [S{ma}][S{mb}]"
                    )
            for title, items in (
                ("Only in " + p["a"]["title"], p["only_in_a"]),
                ("Only in " + p["b"]["title"], p["only_in_b"]),
            ):
                if items:
                    lines += ["", f"### {title}", ""]
                    for it in items[:10]:
                        m = reg.add_chunk(chunk_index[it["chunk_id"]])
                        lines.append(
                            f"- {(it['section'] or 'Untitled').split(' › ')[-1]}: {truncate(it['content'], 160)} [S{m}]"
                        )
            lines.append("")
        deterministic = "\n".join(lines).strip()
        if ctx.llm is None:
            return {"summary_markdown": deterministic, "sources": reg.items}
        # LLM adds similarities/contradictions/implications on top of the verified change list
        for d in s["docs"]:
            for c in d["chunks"][:12]:
                reg.add_chunk(c)
        try:
            r = ctx.llm.complete(
                [
                    {"role": "system", "content": GROUNDED_SYSTEM},
                    {
                        "role": "user",
                        "content": f"<sources>\n{_source_block(reg, max_chars=900)}\n</sources>\n\nA deterministic diff produced this change "
                        f"list (trust it for exact values):\n{deterministic}\n\nWrite a comparison in Markdown with sections "
                        "## Summary, ## Key differences, ## Similarities, ## Contradictions or risks"
                        f"{' (focus: ' + s['focus'] + ')' if s.get('focus') else ''}. Cite every claim with [S#].",
                    },
                ],
                temperature=0.1,
                max_tokens=1500,
            )
            return {
                "summary_markdown": r.text.strip()
                + "\n\n---\n\n<details><summary>Exact change list</summary>\n\n"
                + deterministic
                + "\n\n</details>",
                "sources": reg.items,
            }
        except LLMError:
            return {"summary_markdown": deterministic, "sources": reg.items}

    def finalize(s: CompareState) -> CompareState:
        rep = validate_citations(s["summary_markdown"], SourceRegistry(s["sources"]).as_sources(), ctx.embed)
        return {
            "output": {
                "summary_markdown": rep.answer,
                "pairs": s["pairs"],
                "sources": s["sources"],
                "documents": [{k: d[k] for k in ("id", "title", "file_name")} for d in s["docs"]],
                "validation": rep.as_dict(),
                "mode": "llm" if ctx.llm else "deterministic",
            }
        }

    g = StateGraph(CompareState)
    for name, fn in [("load", load), ("align_and_diff", diff), ("analyze", analyze), ("finalize", finalize)]:
        g.add_node(name, fn)
    g.add_edge(START, "load")
    g.add_edge("load", "align_and_diff")
    g.add_edge("align_and_diff", "analyze")
    g.add_edge("analyze", "finalize")
    g.add_edge("finalize", END)
    return g.compile()


# ============================================================================== Extraction agent
FieldType = Literal["string", "number", "date", "list", "boolean"]

EXTRACTION_TEMPLATES: dict[str, list[dict]] = {
    "contract": [
        {"name": "parties", "type": "list", "description": "the contracting parties"},
        {"name": "effective_date", "type": "date", "description": "date the agreement takes effect"},
        {
            "name": "initial_term",
            "type": "string",
            "description": "initial term or duration of the agreement",
        },
        {"name": "renewal", "type": "string", "description": "renewal clause and notice period"},
        {"name": "payment_terms", "type": "string", "description": "fees, invoicing and payment deadline"},
        {"name": "termination", "type": "string", "description": "termination rights and notice"},
        {"name": "liability_cap", "type": "string", "description": "limitation of liability"},
        {
            "name": "service_level",
            "type": "string",
            "description": "uptime or service level guarantee and credits",
        },
    ],
    "report": [
        {
            "name": "key_metrics",
            "type": "list",
            "description": "key financial or operational metrics with values",
        },
        {"name": "period", "type": "string", "description": "reporting period covered"},
        {"name": "findings", "type": "list", "description": "main findings or highlights"},
        {"name": "risks", "type": "list", "description": "risks identified"},
        {"name": "outlook", "type": "string", "description": "outlook, guidance or recommendations"},
    ],
    "meeting": [
        {"name": "date", "type": "date", "description": "meeting date"},
        {"name": "attendees", "type": "list", "description": "people who attended"},
        {"name": "decisions", "type": "list", "description": "decisions made"},
        {"name": "action_items", "type": "list", "description": "action items with owner and due date"},
    ],
}

_PY_TYPES = {"string": str, "number": float, "date": str, "list": list[str], "boolean": bool}


class ExtractState(TypedDict, total=False):
    schema_name: str
    fields: list[dict]
    sources: list[dict]
    field_sources: dict
    raw: dict
    attempts: int
    errors: list[str]
    result: dict
    mode: str
    output: dict


def build_extraction_graph(ctx: AgentContext):
    from app.ai.config import RetrievalConfig

    def gather(s: ExtractState) -> ExtractState:
        reg = SourceRegistry()
        fmap: dict[str, list[int]] = {}
        rcfg = RetrievalConfig(
            top_k=3,
            query_rewrite=False,
            query_decomposition=False,
            adaptive_retrieval=False,
            min_relevance=0.0,
            use_mmr=False,
        )
        engine = RetrievalEngine(ctx.db, ctx.workspace_id, ctx.kb_ids, rcfg, None, ctx.doc_ids, None)
        for f in s["fields"]:
            out = engine.retrieve(f"{f['name'].replace('_', ' ')}: {f.get('description', '')}", record=False)
            fmap[f["name"]] = [reg.add_source(src) for src in out.sources]
        return {
            "sources": reg.items,
            "field_sources": fmap,
            "attempts": 0,
            "errors": [],
            "mode": "llm" if ctx.llm else "heuristic",
        }

    def extract(s: ExtractState) -> ExtractState:
        reg = SourceRegistry(s["sources"])
        if ctx.llm is None:
            return {"raw": _heuristic_extract(s["fields"], s["field_sources"], reg)}
        spec = "\n".join(
            f"- {f['name']} ({f.get('type', 'string')}): {f.get('description', '')}" for f in s["fields"]
        )
        repair = (
            ("\nYour previous output was invalid: " + "; ".join(s["errors"][-3:])) if s.get("errors") else ""
        )
        try:
            data = _llm_json(
                ctx,
                f"<sources>\n{_source_block(reg, max_chars=1200)}\n</sources>\n\nExtract these fields "
                f'from the sources:\n{spec}\nReturn JSON: {{"fields": {{<name>: {{"value": <value or null>, '
                '"sources": ["S#"], "note": str}}}}}}. Use null when a field is not stated. Dates as '
                f"ISO YYYY-MM-DD when a full date is stated.{repair}",
                1500,
                GROUNDED_SYSTEM,
            )
            return {
                "raw": data.get("fields", {}) if isinstance(data, dict) else {},
                "attempts": s.get("attempts", 0) + 1,
            }
        except (LLMError, ValueError) as e:
            return {
                "raw": {},
                "errors": [*s.get("errors", []), f"unparseable output: {truncate(str(e), 120)}"],
                "attempts": s.get("attempts", 0) + 1,
            }

    def validate(s: ExtractState) -> ExtractState:
        fields_model = create_model(
            "ExtractionResult",
            **{f["name"]: (_PY_TYPES.get(f.get("type", "string"), str) | None, None) for f in s["fields"]},
        )
        reg = SourceRegistry(s["sources"])
        by_marker = {x["marker"]: x for x in reg.items}
        values = {k: (v.get("value") if isinstance(v, dict) else v) for k, v in (s.get("raw") or {}).items()}
        errors: list[str] = []
        if ctx.llm is not None and not s.get("raw"):
            errors = (s.get("errors") or [])[-1:] or ["output contained no fields"]
        try:  # dynamic Pydantic model built from the user's schema
            fields_model(**{k: values.get(k) for k in [f["name"] for f in s["fields"]]})
        except ValidationError as e:
            errors += [f"{'.'.join(map(str, er['loc']))}: {er['msg']}" for er in e.errors()][:6]
        result = {}
        for f in s["fields"]:
            entry = (s.get("raw") or {}).get(f["name"]) or {}
            val = entry.get("value") if isinstance(entry, dict) else entry
            cites = (
                [int(m) for m in re.findall(r"\d+", " ".join(map(str, entry.get("sources", []))))]
                if isinstance(entry, dict)
                else []
            )
            cites = [m for m in cites if m in by_marker]
            text_val = json.dumps(val) if isinstance(val, list | dict) else str(val or "")
            evidence = " ".join(by_marker[m]["excerpt"] for m in cites)
            supported = (
                bool(val not in (None, "", []))
                and bool(cites)
                and (term_overlap(text_val, evidence) >= 0.5 and numbers_in(text_val) <= numbers_in(evidence))
            )
            result[f["name"]] = {
                "value": val,
                "sources": cites,
                "supported": supported,
                "missing": val in (None, "", []),
                "note": entry.get("note") if isinstance(entry, dict) else None,
            }
        return {"result": result, "errors": errors}

    def route(s: ExtractState) -> str:
        if ctx.llm is not None and s.get("errors") and s.get("attempts", 0) < 3:
            return "extract"  # bounded repair loop
        return "finalize"

    def finalize(s: ExtractState) -> ExtractState:
        res = s["result"]
        return {
            "output": {
                "schema": s.get("schema_name"),
                "fields": s["fields"],
                "result": res,
                "data": {k: v["value"] for k, v in res.items()},
                "missing_fields": [k for k, v in res.items() if v["missing"]],
                "unsupported_fields": [k for k, v in res.items() if not v["missing"] and not v["supported"]],
                "sources": s["sources"],
                "validation_errors": s.get("errors", []),
                "attempts": s.get("attempts", 0),
                "mode": s.get("mode"),
            }
        }

    g = StateGraph(ExtractState)
    for name, fn in [
        ("gather_evidence", gather),
        ("extract", extract),
        ("validate", validate),
        ("finalize", finalize),
    ]:
        g.add_node(name, fn)
    g.add_edge(START, "gather_evidence")
    g.add_edge("gather_evidence", "extract")
    g.add_edge("extract", "validate")
    g.add_conditional_edges("validate", route, {"extract": "extract", "finalize": "finalize"})
    g.add_edge("finalize", END)
    return g.compile()


def _heuristic_extract(fields: list[dict], fmap: dict[str, list[int]], reg: SourceRegistry) -> dict:
    """No-LLM extraction: typed patterns over the best evidence; text fields get the best sentence."""
    from app.ai.text import split_sentences

    by_marker = {x["marker"]: x for x in reg.items}
    out = {}
    for f in fields:
        markers = fmap.get(f["name"], [])
        query = f"{f['name'].replace('_', ' ')} {f.get('description', '')}"
        scored = []
        for m in markers:
            for i, sent in enumerate(split_sentences(by_marker[m]["excerpt"])):
                scored.append((term_overlap(query, sent), m, i, sent))
        scored.sort(key=lambda t: -t[0])
        if not scored or scored[0][0] < 0.15:
            out[f["name"]] = {"value": None, "sources": [], "note": "not found"}
            continue
        top, m, _, sent = scored[0]
        val: Any = sent
        if f.get("type", "string") == "string":
            # text fields often span two related sentences of the same passage
            extra = [x for x in scored[1:4] if x[1] == m and x[0] >= max(0.15, 0.6 * top)]
            if extra:
                val = " ".join(x[3] for x in sorted([scored[0], extra[0]], key=lambda x: x[2]))
        if f.get("type") == "date":
            ds = intel.find_dates(sent)
            val = (
                ds[0].sort_key.isoformat()
                if ds and ds[0].precision == "day"
                else (ds[0].text if ds else None)
            )
        elif f.get("type") == "number":
            nums = sorted(numbers_in(sent))
            try:
                val = float(nums[0].rstrip("%")) if nums else None
            except ValueError:
                val = None
        elif f.get("type") == "list":
            ents = intel.extract_entities(sent)
            val = ents["organizations"] or ents["people"] or [sent]
        out[f["name"]] = {
            "value": val,
            "sources": [f"S{m}"],
            "note": "heuristic (no LLM): best matching sentence",
        }
    return out


# ============================================================================== Timeline workflow
class TimelineState(TypedDict, total=False):
    chunks: list[dict]
    events: list[dict]
    sources: list[dict]
    output: dict


def build_timeline_graph(ctx: AgentContext):
    from app.ai.text import split_sentences

    def gather(_: TimelineState) -> TimelineState:
        return {"chunks": load_chunks(ctx.db, ctx.workspace_id, ctx.doc_ids or None, ctx.kb_ids, limit=500)}

    def extract(s: TimelineState) -> TimelineState:
        reg = SourceRegistry()
        events, seen = [], set()
        for c in s["chunks"]:
            if c["content"].lstrip().startswith("|"):
                continue
            for sent in split_sentences(c["content"]):
                for d in intel.find_dates(sent):
                    key = (d.sort_key, sent[:80])
                    if key in seen or len(sent.split()) < 4:
                        continue
                    seen.add(key)
                    ents = intel.extract_entities(sent)
                    events.append(
                        {
                            "date": d.sort_key.isoformat(),
                            "date_text": d.text,
                            "precision": d.precision,
                            "event": truncate(sent, 300),
                            "people": ents["people"],
                            "organizations": ents["organizations"],
                            "source": reg.add_chunk(c),
                            "document_title": c["title"],
                        }
                    )
        events.sort(key=lambda e: (e["date"], e["document_title"]))
        return {"events": events[:200], "sources": reg.items}

    def refine(s: TimelineState) -> TimelineState:
        if ctx.llm is None or not s["events"]:
            return {}
        try:
            payload = [
                {"i": i, "date": e["date_text"], "text": e["event"]} for i, e in enumerate(s["events"][:60])
            ]
            data = _llm_json(
                ctx,
                "Rewrite each event as a short headline (max 12 words) describing what happens and "
                'who acts. Do not change dates. JSON {"events": [{"i": int, "headline": str, '
                '"actors": [str]}]}.\n<data>' + json.dumps(payload) + "</data>",
                1500,
            )
            events = list(s["events"])
            for it in data.get("events", []):
                i = int(it.get("i", -1))
                if 0 <= i < len(events):
                    events[i] = {
                        **events[i],
                        "headline": str(it.get("headline", ""))[:160],
                        "actors": [str(a) for a in it.get("actors", [])][:6],
                    }
            return {"events": events}
        except (LLMError, ValueError, TypeError):
            return {}

    def finalize(s: TimelineState) -> TimelineState:
        return {
            "output": {
                "events": s["events"],
                "sources": s["sources"],
                "mode": "llm" if ctx.llm else "deterministic",
            }
        }

    g = StateGraph(TimelineState)
    for name, fn in [
        ("gather", gather),
        ("extract_events", extract),
        ("refine", refine),
        ("finalize", finalize),
    ]:
        g.add_node(name, fn)
    g.add_edge(START, "gather")
    g.add_edge("gather", "extract_events")
    g.add_edge("extract_events", "refine")
    g.add_edge("refine", "finalize")
    g.add_edge("finalize", END)
    return g.compile()


BUILDERS = {
    "research": build_research_graph,
    "analysis": build_analysis_graph,
    "summary": build_summary_graph,
    "comparison": build_comparison_graph,
    "extraction": build_extraction_graph,
    "timeline": build_timeline_graph,
}
