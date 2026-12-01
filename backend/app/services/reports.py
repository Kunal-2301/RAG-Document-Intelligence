"""Report Generation Agent: template → per-section evidence retrieval + grounded writing with a report-wide
citation registry → executive summary synthesised last → verification. Exports to Markdown, DOCX and PDF."""

from __future__ import annotations

import html
import io
import logging
import re
import uuid

from sqlalchemy import select

from app.ai.agents.workflows import SourceRegistry, remap_markers
from app.ai.generation.answer import validate_citations
from app.ai.providers.llm import LLMError, UsageContext, usage_ctx
from app.ai.text import truncate
from app.core.db import SessionLocal, session_scope
from app.models import Report, ReportSection
from app.models.base import utcnow
from app.services.rag import RAGRunner, effective_config, embed_fn_for

log = logging.getLogger("documind.reports")

TEMPLATES: dict[str, list[tuple[str, str]]] = {
    "research": [
        ("Executive summary", "__summary__"),
        ("Background", "context and background of the topic"),
        ("Key findings", "the most important facts and figures"),
        ("Risks and uncertainties", "risks, uncertainties, contradictions"),
        ("Recommendations", "recommendations or next steps stated in the documents"),
        ("Information gaps", "what the documents do not cover"),
    ],
    "executive_summary": [
        ("Bottom line", "__summary__"),
        ("Key facts", "the key facts and figures"),
        ("Implications", "implications and impact"),
        ("Next steps", "planned actions and next steps"),
    ],
    "document_analysis": [
        ("Overview", "what the documents are and their purpose"),
        ("Key entities and figures", "parties, people, organisations, amounts and dates"),
        ("Notable provisions or findings", "notable clauses, findings or requirements"),
        ("Open questions", "ambiguities and open questions"),
    ],
    "comparison": [
        ("Overview", "__summary__"),
        ("Key differences", "differences between the documents, including changed numbers and dates"),
        ("Similarities", "what the documents have in common"),
        ("Contradictions", "conflicting statements between documents"),
    ],
    "compliance_checklist": [
        ("Requirements", "requirements, obligations and rules stated"),
        ("Evidence of compliance", "statements showing requirements are met"),
        ("Gaps", "requirements without evidence"),
        ("Actions", "actions needed"),
    ],
    "meeting_brief": [
        ("Context", "background of the meeting topics"),
        ("Decisions", "decisions made"),
        ("Action items", "action items with owners and dates"),
        ("Open issues", "unresolved issues"),
    ],
    "technical": [
        ("Overview", "what the system does"),
        ("Components and interfaces", "components, APIs, endpoints and integrations"),
        ("Constraints and limits", "limits, quotas, requirements"),
        ("Troubleshooting", "errors and how to resolve them"),
    ],
    "custom": [],
}


def create_sections(report: Report, custom: list[dict] | None) -> list[ReportSection]:
    spec = [(c["title"], c.get("instructions", "")) for c in (custom or [])] or TEMPLATES.get(
        report.report_type, []
    )
    return [
        ReportSection(report_id=report.id, position=i, title=t[:300], instructions=ins)
        for i, (t, ins) in enumerate(spec)
    ]


def _registry(sections: list[ReportSection], exclude: uuid.UUID | None = None) -> SourceRegistry:
    items = {}
    for s in sections:
        if exclude and s.id == exclude:
            continue
        for c in s.citations or []:
            items[c["marker"]] = c
    return SourceRegistry([items[k] for k in sorted(items)])


def execute_report(report_id: uuid.UUID, only_section: uuid.UUID | None = None) -> None:
    with session_scope() as db:
        rep = db.get(Report, report_id)
        if rep is None:
            return
        rep.status, rep.error = "running", None
        meta = {
            "ws": rep.workspace_id,
            "user": rep.created_by,
            "kbs": list(rep.knowledge_base_ids),
            "docs": list(rep.document_ids),
            "topic": rep.topic,
            "type": rep.report_type,
        }
    usage_ctx.set(UsageContext(meta["ws"], meta["user"], "report"))
    db = SessionLocal()
    try:
        rep = db.get(Report, report_id)
        cfg = effective_config(db, meta["ws"], meta["kbs"])
        runner = RAGRunner(
            db, meta["ws"], meta["kbs"], cfg, meta["docs"], user_id=meta["user"], source="report"
        )
        sections = list(
            db.scalars(
                select(ReportSection)
                .where(ReportSection.report_id == report_id)
                .order_by(ReportSection.position)
            )
        )
        targets = [s for s in sections if (only_section is None or s.id == only_section)]
        body_secs = [s for s in targets if s.instructions != "__summary__"]
        summary_secs = [s for s in targets if s.instructions == "__summary__"]
        reg = _registry(sections, exclude=only_section)
        for i, sec in enumerate(body_secs):
            sec.status = "running"
            db.commit()
            q = f"{meta['topic']} — {sec.title}" + (f": {sec.instructions}" if sec.instructions else "")
            res = runner.answer(q, style="detailed")
            local = {}
            used = []
            for c in res.citations:
                if c["used_in_answer"] or res.mode == "extractive":
                    src = next(x for x in res.outcome.sources if x.marker == c["marker"])
                    local[c["marker"]] = reg.add_source(src)
                    used.append(local[c["marker"]])
            sec.content = remap_markers(res.answer, local).strip()
            sec.citations = [x for x in reg.items if x["marker"] in set(used)]
            sec.evidence_quality = res.evidence_quality
            sec.status, sec.edited = "completed", False
            rep.progress = round((i + 1) / max(1, len(targets)), 3)
            db.commit()
        for sec in summary_secs:
            sec.content, sec.citations = _summary_section(runner, meta["topic"], sections, reg)
            sec.evidence_quality = None
            sec.status, sec.edited = "completed", False
            db.commit()
        rep.status, rep.progress, rep.updated_at = "completed", 1.0, utcnow()
        db.commit()
    except Exception as e:  # noqa: BLE001
        log.exception("report_failed")
        db.rollback()
        rep = db.get(Report, report_id)
        rep.status, rep.error = "failed", f"{type(e).__name__}: {truncate(str(e), 300)}"
        for s in db.scalars(
            select(ReportSection).where(
                ReportSection.report_id == report_id, ReportSection.status == "running"
            )
        ):
            s.status = "failed"
        db.commit()
    finally:
        db.close()


def _summary_section(
    runner: RAGRunner, topic: str, sections: list[ReportSection], reg: SourceRegistry
) -> tuple[str, list]:
    bodies = [s for s in sections if s.instructions != "__summary__" and s.content]
    if runner.llm is not None and bodies:
        try:
            joined = "\n\n".join(f"## {s.title}\n{s.content}" for s in bodies)
            r = runner.llm.complete(
                [
                    {
                        "role": "system",
                        "content": "You write executive summaries of cited reports. Keep the "
                        "[S#] markers from the text; never invent new markers or facts.",
                    },
                    {
                        "role": "user",
                        "content": f"Topic: {topic}\n\n{joined}\n\nWrite a 4-6 bullet executive "
                        "summary of the report above, keeping citations.",
                    },
                ],
                temperature=0.1,
                max_tokens=600,
            )
            rep = validate_citations(r.text, reg.as_sources(), embed_fn_for(runner.db, runner.kb_ids))
            used = sorted(int(m) for m in re.findall(r"\[S(\d+)\]", rep.answer))
            return rep.answer.strip(), [x for x in reg.items if x["marker"] in used]
        except LLMError:
            pass
    lines = []
    for s in bodies:
        first = next((ln.strip("-• ").strip() for ln in s.content.splitlines() if "[S" in ln), None)
        if first:
            lines.append(f"- **{s.title}:** {first}")
    used = sorted({int(m) for ln in lines for m in re.findall(r"\[S(\d+)\]", ln)})
    return ("\n".join(lines) or "No cited findings were available to summarise."), [
        x for x in reg.items if x["marker"] in used
    ]


# ------------------------------------------------------------------------------------------ exports
def report_markdown(rep: Report, sections: list[ReportSection]) -> str:
    out = [
        f"# {rep.title}",
        "",
        f"*{rep.report_type.replace('_', ' ').title()} · generated by DocuMind AI on "
        f"{rep.updated_at:%Y-%m-%d} · every claim is cited to the source documents*",
        "",
    ]
    if rep.topic:
        out += [f"**Topic:** {rep.topic}", ""]
    for s in sections:
        out += [f"## {s.title}", "", s.content or "_(empty)_", ""]
    reg = _registry(sections)
    if reg.items:
        out += ["## Sources", ""]
        for c in reg.items:
            out.append(
                f"- **[S{c['marker']}]** {c['document_title']} ({c['file_name']}{', ' + c['location'] if c.get('location') else ''})"
            )
    return "\n".join(out).strip() + "\n"


def _inline(s: str) -> str:
    s = html.escape(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*", r"<i>\1</i>", s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    return re.sub(r"\[(S\d+)\]", r"<sup>[\1]</sup>", s)


def markdown_to_html(md: str) -> str:
    """Minimal, safe Markdown → HTML (escaped first) for PDF rendering."""
    out, in_list, table = [], False, []

    def flush_table():
        nonlocal table
        if table:
            rows = [r for r in table if not re.match(r"^\|\s*-", r)]
            cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
            h = "".join(f"<th>{_inline(c)}</th>" for c in cells[0])
            b = "".join("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>" for r in cells[1:])
            out.append(f"<table><tr>{h}</tr>{b}</table>")
            table = []

    for line in md.splitlines():
        if line.strip().startswith("|"):
            table.append(line)
            continue
        flush_table()
        m = re.match(r"^(#{1,4})\s+(.*)", line)
        if re.match(r"^\s*[-*]\s+", line):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{_inline(re.sub(r'^\s*[-*]\s+', '', line))}</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if m:
            n = len(m.group(1))
            out.append(f"<h{n}>{_inline(m.group(2))}</h{n}>")
        elif line.strip() and not line.strip().startswith(("<details", "</details", "<summary", "---")):
            out.append(f"<p>{_inline(line)}</p>")
    flush_table()
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


def report_pdf(rep: Report, sections: list[ReportSection]) -> bytes:
    import pymupdf

    body = markdown_to_html(report_markdown(rep, sections))
    css = (
        "body{font-family:sans-serif;font-size:10pt;line-height:1.4} h1{font-size:18pt} h2{font-size:13pt;margin-top:12pt}"
        "sup{font-size:7pt;color:#555} table{border-collapse:collapse} td,th{border:1px solid #999;padding:2px 4px}"
    )
    story = pymupdf.Story(html=body, user_css=css)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    rect = pymupdf.paper_rect("a4")
    more = True
    while more:
        dev = writer.begin_page(rect)
        more, _ = story.place(rect + (50, 50, -50, -50))
        story.draw(dev)
        writer.end_page()
    writer.close()
    return buf.getvalue()


def report_docx(rep: Report, sections: list[ReportSection]) -> bytes:
    from docx import Document as Docx

    d = Docx()
    d.core_properties.title = rep.title
    for line in report_markdown(rep, sections).splitlines():
        m = re.match(r"^(#{1,4})\s+(.*)", line)
        if m:
            d.add_heading(m.group(2), level=min(len(m.group(1)) - 1, 3) if len(m.group(1)) > 1 else 0)
        elif re.match(r"^\s*[-*]\s+", line):
            _rich(d.add_paragraph(style="List Bullet"), re.sub(r"^\s*[-*]\s+", "", line))
        elif line.strip() and not line.startswith(("|", "<", "---")):
            _rich(d.add_paragraph(), line)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _rich(p, text: str) -> None:
    for part in re.split(r"(\*\*.+?\*\*)", text):
        if part.startswith("**") and part.endswith("**"):
            p.add_run(part[2:-2]).bold = True
        elif part:
            p.add_run(part.replace("*", ""))
