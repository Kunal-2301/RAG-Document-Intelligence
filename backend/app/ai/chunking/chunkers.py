"""Chunking strategies.

structure    — (default) groups blocks under their heading path, never crosses section or page
               boundaries, keeps tables/lists intact, adds sentence-level overlap.
recursive    — LangChain RecursiveCharacterTextSplitter over each page/section (headings → paragraphs →
               sentences → words), sections tracked from the heading stack.
semantic     — splits where the embedding distance between adjacent sentences exceeds a percentile
               breakpoint (Kamradt-style), bounded by the max chunk size.
parent_child — structure-aware parents (~parent_chunk_size tokens, not retrievable) split into small
               retrievable children; retrieval matches children and can expand to the parent.

Tables are always table-aware: a table that does not fit is split by rows with its header repeated, and
spreadsheet row ranges are kept in chunk metadata.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from app.ai.config import ChunkingConfig
from app.ai.ingestion.parsers import Block, ParsedDocument, table_to_markdown
from app.ai.text import estimate_tokens, split_sentences


@dataclass
class ChunkDraft:
    content: str
    section: str | None
    heading_path: list[str]
    page_start: int | None
    page_end: int | None
    kind: str = "standalone"  # standalone | parent | child | table
    source_type: str = "text"
    metadata: dict[str, Any] = field(default_factory=dict)
    parent_ref: int | None = None
    is_retrievable: bool = True

    @property
    def tokens(self) -> int:
        return estimate_tokens(self.content)


@dataclass
class _Unit:
    """A block annotated with its heading path; the atomic input to every strategy."""

    block: Block
    path: list[str]


def _annotate(doc: ParsedDocument) -> list[_Unit]:
    stack: list[tuple[int, str]] = []
    units: list[_Unit] = []
    for b in doc.blocks:
        if b.kind == "heading":
            while stack and stack[-1][0] >= b.level:
                stack.pop()
            stack.append((b.level, b.text))
            continue
        units.append(_Unit(b, [h for _, h in stack]))
    # headings with no body (e.g. title-only slides) still carry information
    if not units and doc.blocks:
        units = [_Unit(b, []) for b in doc.blocks]
    return units


def _source_type(b: Block) -> str:
    if b.meta.get("ocr"):
        return "ocr"
    if b.meta.get("sheet"):
        return "sheet"
    if b.kind == "table":
        return "table"
    if b.meta.get("slide"):
        return "slide"
    return "text"


def _split_table(b: Block, max_tokens: int) -> list[tuple[str, dict]]:
    """Split a table by rows, repeating the header. Returns (markdown, meta) pieces."""
    if estimate_tokens(b.text) <= max_tokens:
        return [(b.text, {k: v for k, v in b.meta.items() if k != "rows"})]
    if "rows" in b.meta and isinstance(b.meta["rows"], list):  # spreadsheet rows with row numbers
        header, rows = b.meta["header"], b.meta["rows"]
        out, cur = [], []
        for row in rows:
            cand = cur + [row]
            if cur and estimate_tokens(table_to_markdown([r for _, r in cand], header=header)) > max_tokens:
                out.append(cur)
                cur = [row]
            else:
                cur = cand
        if cur:
            out.append(cur)
        base = {k: v for k, v in b.meta.items() if k not in ("rows",)}
        return [
            (
                table_to_markdown([r for _, r in part], header=header),
                {**base, "row_start": part[0][0], "row_end": part[-1][0]},
            )
            for part in out
        ]
    lines = b.text.split("\n")
    header, body = lines[:2], lines[2:]
    out, cur = [], []
    for ln in body:
        if cur and estimate_tokens("\n".join(header + cur + [ln])) > max_tokens:
            out.append(cur)
            cur = []
        cur.append(ln)
    if cur:
        out.append(cur)
    return [
        ("\n".join(header + part), {"table_part": i + 1, "table_parts": len(out)})
        for i, part in enumerate(out)
    ]


def _split_text(text: str, max_tokens: int) -> list[str]:
    """Split an oversized paragraph by sentences, then by words as a last resort."""
    if estimate_tokens(text) <= max_tokens:
        return [text]
    pieces, cur = [], ""
    for s in split_sentences(text) or [text]:
        if estimate_tokens(s) > max_tokens:
            ws = s.split()
            step = max(1, int(max_tokens / 1.3))
            for i in range(0, len(ws), step):
                if cur:
                    pieces.append(cur)
                    cur = ""
                pieces.append(" ".join(ws[i : i + step]))
            continue
        cand = f"{cur} {s}".strip() if cur else s
        if cur and estimate_tokens(cand) > max_tokens:
            pieces.append(cur)
            cur = s
        else:
            cur = cand
    if cur:
        pieces.append(cur)
    return pieces


def _tail_overlap(text: str, overlap_tokens: int) -> str:
    if overlap_tokens <= 0:
        return ""
    sents = split_sentences(text)
    out: list[str] = []
    for s in reversed(sents):
        if estimate_tokens(" ".join([s, *out])) > overlap_tokens:
            break
        out.insert(0, s)
    return " ".join(out)


def _section(path: list[str]) -> str | None:
    return " › ".join(path)[:500] if path else None


def _group_key(u: _Unit, paged: bool) -> tuple:
    return (tuple(u.path), u.block.page if paged else None)


def structure_chunks(
    doc: ParsedDocument, cfg: ChunkingConfig, max_tokens: int | None = None, overlap: int | None = None
) -> list[ChunkDraft]:
    max_tokens = max_tokens or cfg.chunk_size
    overlap = cfg.chunk_overlap if overlap is None else overlap
    paged = doc.has_pages
    drafts: list[ChunkDraft] = []
    units = _annotate(doc)

    i = 0
    while i < len(units):
        key = _group_key(units[i], paged)
        group = []
        while i < len(units) and _group_key(units[i], paged) == key:
            group.append(units[i])
            i += 1
        path, page = list(key[0]), key[1]
        buf: list[str] = []
        buf_meta: dict[str, Any] = {}
        carry = ""

        def flush(path=path, page=page) -> None:
            nonlocal buf, carry, buf_meta
            if not buf:
                return
            body = "\n\n".join(buf)
            content = f"{carry}\n\n{body}".strip() if carry else body
            drafts.append(
                ChunkDraft(
                    content,
                    _section(path),
                    path,
                    page,
                    page,
                    source_type=buf_meta.get("source_type", "text"),
                    metadata={k: v for k, v in buf_meta.items() if k != "source_type"}
                    | ({"overlap_prefix_chars": len(carry)} if carry else {}),
                )
            )
            carry = _tail_overlap(body, overlap)
            buf, buf_meta = [], {}

        for u in group:
            b = u.block
            if b.kind == "table" and cfg.table_aware:
                flush()
                carry = ""
                for md, meta in _split_table(b, max_tokens):
                    drafts.append(
                        ChunkDraft(
                            md,
                            _section(path),
                            path,
                            page,
                            page,
                            kind="table",
                            source_type=_source_type(b),
                            metadata=meta,
                        )
                    )
                continue
            for piece in _split_text(b.text, max_tokens):
                cand = "\n\n".join(buf + [piece])
                if buf and estimate_tokens(cand) + estimate_tokens(carry) > max_tokens:
                    flush()
                buf.append(piece)
                st = _source_type(b)
                if st != "text":
                    buf_meta["source_type"] = st
                if b.meta.get("ocr_confidence") is not None:
                    buf_meta["ocr_confidence"] = b.meta["ocr_confidence"]
                if b.meta.get("notes"):
                    buf_meta["speaker_notes"] = True
                if b.meta.get("sheet"):
                    buf_meta["sheet"] = b.meta["sheet"]
        flush()
    return _merge_tiny(drafts, cfg.min_chunk_tokens, max_tokens)


def _merge_tiny(drafts: list[ChunkDraft], min_tokens: int, max_tokens: int) -> list[ChunkDraft]:
    out: list[ChunkDraft] = []
    for d in drafts:
        prev = out[-1] if out else None
        if (
            prev is not None
            and d.tokens < min_tokens
            and d.kind == prev.kind == "standalone"
            and prev.page_end == d.page_start
            and prev.tokens + d.tokens <= max_tokens
        ):
            prev.content = f"{prev.content}\n\n{d.content}"
            continue
        out.append(d)
    return [d for d in out if d.content.strip()]


def recursive_chunks(doc: ParsedDocument, cfg: ChunkingConfig) -> list[ChunkDraft]:
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=cfg.chunk_size * 4,
        chunk_overlap=cfg.chunk_overlap * 4,
        separators=["\n## ", "\n### ", "\n\n", "\n", ". ", "? ", "! ", "; ", ", ", " ", ""],
        keep_separator="end",
    )
    drafts: list[ChunkDraft] = []
    units = _annotate(doc)
    paged = doc.has_pages
    i = 0
    while i < len(units):
        key = _group_key(units[i], paged)
        group = []
        while i < len(units) and _group_key(units[i], paged) == key:
            group.append(units[i])
            i += 1
        path, page = list(key[0]), key[1]
        text_parts = []
        for u in group:
            if u.block.kind == "table" and cfg.table_aware:
                for md, meta in _split_table(u.block, cfg.chunk_size):
                    drafts.append(
                        ChunkDraft(
                            md,
                            _section(path),
                            path,
                            page,
                            page,
                            kind="table",
                            source_type=_source_type(u.block),
                            metadata=meta,
                        )
                    )
            else:
                text_parts.append(u.block.text)
        for piece in splitter.split_text("\n\n".join(text_parts)):
            if piece.strip():
                drafts.append(
                    ChunkDraft(
                        piece.strip(),
                        _section(path),
                        path,
                        page,
                        page,
                        source_type=_source_type(group[0].block),
                    )
                )
    return _merge_tiny(drafts, cfg.min_chunk_tokens, cfg.chunk_size)


def semantic_chunks(
    doc: ParsedDocument, cfg: ChunkingConfig, embed: Callable[[list[str]], list[list[float]]]
) -> list[ChunkDraft]:
    drafts: list[ChunkDraft] = []
    units = _annotate(doc)
    paged = doc.has_pages
    i = 0
    while i < len(units):
        key = _group_key(units[i], paged)
        group = []
        while i < len(units) and _group_key(units[i], paged) == key:
            group.append(units[i])
            i += 1
        path, page = list(key[0]), key[1]
        sentences: list[str] = []
        for u in group:
            if u.block.kind in ("table", "code") and cfg.table_aware:
                for md, meta in _split_table(u.block, cfg.chunk_size):
                    drafts.append(
                        ChunkDraft(
                            md,
                            _section(path),
                            path,
                            page,
                            page,
                            kind="table",
                            source_type=_source_type(u.block),
                            metadata=meta,
                        )
                    )
            else:
                sentences.extend(split_sentences(u.block.text))
        if not sentences:
            continue
        if len(sentences) < 3:
            groups = [sentences]
        else:
            # embed each sentence with a 1-sentence window either side for stability
            windows = [" ".join(sentences[max(0, k - 1) : k + 2]) for k in range(len(sentences))]
            vecs = np.array(embed(windows), dtype=np.float32)
            vecs /= np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-9
            dist = 1 - np.sum(vecs[:-1] * vecs[1:], axis=1)
            threshold = float(np.percentile(dist, cfg.semantic_breakpoint_percentile))
            groups, cur = [], [sentences[0]]
            for k in range(1, len(sentences)):
                too_big = estimate_tokens(" ".join(cur + [sentences[k]])) > cfg.chunk_size
                if dist[k - 1] > threshold or too_big:
                    groups.append(cur)
                    cur = []
                cur.append(sentences[k])
            groups.append(cur)
        for g in groups:
            for piece in _split_text(" ".join(g), cfg.chunk_size):
                drafts.append(
                    ChunkDraft(
                        piece,
                        _section(path),
                        path,
                        page,
                        page,
                        source_type=_source_type(group[0].block),
                        metadata={"semantic": True},
                    )
                )
    return _merge_tiny(drafts, cfg.min_chunk_tokens, cfg.chunk_size)


def parent_child_chunks(doc: ParsedDocument, cfg: ChunkingConfig) -> list[ChunkDraft]:
    parents = structure_chunks(doc, cfg, max_tokens=cfg.parent_chunk_size, overlap=0)
    out: list[ChunkDraft] = []
    for p in parents:
        if p.kind == "table":  # tables are already precise; keep them standalone & retrievable
            out.append(p)
            continue
        p.kind, p.is_retrievable = "parent", False
        parent_idx = len(out)
        out.append(p)
        children = _split_text(p.content, cfg.chunk_size)
        if len(children) == 1:  # small parent: make it directly retrievable instead of duplicating
            p.kind, p.is_retrievable = "standalone", True
            continue
        prev_tail = ""
        for c in children:
            content = f"{prev_tail} {c}".strip() if prev_tail else c
            out.append(
                ChunkDraft(
                    content,
                    p.section,
                    p.heading_path,
                    p.page_start,
                    p.page_end,
                    kind="child",
                    source_type=p.source_type,
                    metadata=dict(p.metadata),
                    parent_ref=parent_idx,
                )
            )
            prev_tail = _tail_overlap(c, cfg.chunk_overlap)
    return out


def chunk_document(
    doc: ParsedDocument,
    cfg: ChunkingConfig,
    embed: Callable[[list[str]], list[list[float]]] | None = None,
) -> list[ChunkDraft]:
    if cfg.strategy == "recursive":
        drafts = recursive_chunks(doc, cfg)
    elif cfg.strategy == "semantic":
        if embed is None:
            raise ValueError("semantic chunking requires an embedding function")
        drafts = semantic_chunks(doc, cfg, embed)
    elif cfg.strategy == "parent_child":
        drafts = parent_child_chunks(doc, cfg)
    else:
        drafts = structure_chunks(doc, cfg)
    for d in drafts:
        if (
            d.kind == "standalone"
            and d.source_type in ("table", "sheet")
            and d.content.lstrip().startswith("|")
        ):
            d.kind = "table"
    return drafts
