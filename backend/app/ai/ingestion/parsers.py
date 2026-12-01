"""Structure-preserving document parsers.

Every parser emits a ParsedDocument: ordered Blocks (heading / paragraph / list / table / code / notes)
carrying page numbers and metadata, plus per-page text for the viewer. Nothing is flattened to a blob
until chunking, so chunkers can respect headings, tables, slides, sheets and rows.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import shutil
import statistics
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePath
from typing import Any

from app.ai.text import normalize_text

log = logging.getLogger(__name__)

MAX_SHEET_ROWS = 20000
ROWS_PER_TABLE_BLOCK = 25


class ParseError(Exception):
    """Raised for unrecoverable, user-explainable parse problems."""


@dataclass
class Block:
    kind: str  # heading | paragraph | list | table | code | notes
    text: str
    page: int | None = None
    level: int = 0
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedPage:
    number: int
    text: str
    label: str | None = None
    is_ocr: bool = False
    ocr_confidence: float | None = None
    width: float | None = None
    height: float | None = None
    quality: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedDocument:
    blocks: list[Block]
    pages: list[ParsedPage]
    title: str | None = None
    author: str | None = None
    created_at: datetime | None = None
    language: str | None = None
    has_pages: bool = False  # whether page numbers are meaningful for citations
    page_unit: str = "page"  # page | slide | sheet | document
    metadata: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- helpers
def table_to_markdown(rows: list[list[Any]], header: list[Any] | None = None) -> str:
    def cell(v: Any) -> str:
        s = "" if v is None else str(v)
        return re.sub(r"\s+", " ", s).replace("|", "\\|").strip()

    rows = [[cell(c) for c in r] for r in rows]
    hdr = [cell(c) for c in header] if header is not None else (rows.pop(0) if rows else [])
    width = max([len(hdr)] + [len(r) for r in rows]) if (hdr or rows) else 0
    if width == 0:
        return ""
    hdr = hdr + [""] * (width - len(hdr))
    lines = ["| " + " | ".join(h or f"col{i + 1}" for i, h in enumerate(hdr)) + " |", "|" + " --- |" * width]
    for r in rows:
        r = r + [""] * (width - len(r))
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


_BULLET_RE = re.compile(r"^\s*(?:[•●◦▪‣∙\-\*–]|\(?\d{1,3}[.)]|\(?[a-zA-Z][.)])\s+")


def ocr_available() -> bool:
    try:
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    return shutil.which("tesseract") is not None


def ocr_image(image: Any) -> tuple[str, float | None]:
    """OCR a PIL image. Returns (text, mean word confidence 0..100)."""
    import pytesseract

    data = pytesseract.image_to_data(image, output_type=pytesseract.Output.DICT)
    words, confs, lines = [], [], {}
    for i, w in enumerate(data["text"]):
        if not w.strip():
            continue
        conf = float(data["conf"][i])
        if conf >= 0:
            confs.append(conf)
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append(w)
        words.append(w)
    text = "\n".join(" ".join(v) for _, v in sorted(lines.items()))
    return text, (round(statistics.mean(confs), 1) if confs else None)


def detect_language(text: str) -> str | None:
    sample = text[:5000].strip()
    if len(sample) < 40:
        return None
    try:
        from langdetect import DetectorFactory, detect

        DetectorFactory.seed = 0
        return detect(sample)
    except Exception:  # noqa: BLE001
        return None


def _garbled_ratio(text: str) -> float:
    if not text:
        return 0.0
    bad = sum(1 for c in text if c == "�" or (not c.isprintable() and c not in "\n\t"))
    return bad / len(text)


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _pdf_date(s: str | None) -> datetime | None:
    if not s:
        return None
    m = re.match(r"D:(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?", s)
    if not m:
        return None
    parts = [int(p) if p else d for p, d in zip(m.groups(), (1970, 1, 1, 0, 0, 0), strict=True)]
    try:
        return datetime(*parts, tzinfo=UTC)
    except ValueError:
        return None


# ---------------------------------------------------------------- PDF
def parse_pdf(data: bytes, file_name: str) -> ParsedDocument:
    import pymupdf

    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as e:  # noqa: BLE001
        raise ParseError(f"Could not open PDF: {e}") from e
    if doc.needs_pass:
        raise ParseError("The PDF is password-protected. Remove the password and upload again.")
    from app.core.config import get_settings

    if doc.page_count > get_settings().max_pages_per_document:
        raise ParseError(
            f"PDF has {doc.page_count} pages; the limit is {get_settings().max_pages_per_document}."
        )

    meta = doc.metadata or {}
    warnings: list[str] = []
    can_ocr = ocr_available()
    raw_blocks: list[dict] = []  # collected first, classified once the body font size is known
    pages: list[ParsedPage] = []
    sizes: list[tuple[float, int]] = []
    ocr_pages = 0

    for pno, page in enumerate(doc, start=1):
        rect = page.rect
        page_text = page.get_text("text") or ""
        table_regions: list[tuple[tuple[float, float, float, float], list[list[Any]]]] = []
        try:
            for t in page.find_tables().tables:
                rows = t.extract()
                if len(rows) >= 2 and max(len(r) for r in rows) >= 2:
                    table_regions.append((tuple(t.bbox), rows))
        except Exception:  # noqa: BLE001 - fall back to pdfplumber's table finder
            table_regions = _pdfplumber_tables(data, pno)

        quality: dict[str, Any] = {"chars": len(page_text.strip())}
        garbled = _garbled_ratio(page_text)
        has_images = bool(page.get_images(full=False))
        needs_ocr = (len(page_text.strip()) < 25 and has_images) or garbled > 0.15
        quality["garbled_ratio"] = round(garbled, 3)

        if needs_ocr:
            if can_ocr:
                from PIL import Image

                pix = page.get_pixmap(dpi=200)
                img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                text, conf = ocr_image(img)
                text = normalize_text(text)
                ocr_pages += 1
                pages.append(ParsedPage(pno, text, None, True, conf, rect.width, rect.height, quality))
                for para in re.split(r"\n{2,}", text):
                    if para.strip():
                        raw_blocks.append(
                            {
                                "text": para.strip(),
                                "page": pno,
                                "size": 0,
                                "bold": False,
                                "ocr": True,
                                "conf": conf,
                            }
                        )
                continue
            warnings.append(
                f"Page {pno} looks scanned but OCR (Tesseract) is not installed; text may be missing."
            )
            quality["ocr_needed_unavailable"] = True
        if not page_text.strip() and not table_regions:
            quality["empty"] = True

        pages.append(
            ParsedPage(pno, normalize_text(page_text), None, False, None, rect.width, rect.height, quality)
        )

        emitted_tables: set[int] = set()
        d = page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)
        for b in d.get("blocks", []):
            if b.get("type") != 0:
                continue
            x0, y0, x1, y1 = b["bbox"]
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            inside = next(
                (
                    i
                    for i, (bb, _) in enumerate(table_regions)
                    if bb[0] <= cx <= bb[2] and bb[1] <= cy <= bb[3]
                ),
                None,
            )
            if inside is not None:
                if inside not in emitted_tables:
                    emitted_tables.add(inside)
                    raw_blocks.append({"table": table_regions[inside][1], "page": pno, "y": y0})
                continue
            lines = []
            max_size, bold, chars = 0.0, True, 0
            for line in b.get("lines", []):
                spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
                if not spans:
                    continue
                lines.append("".join(s["text"] for s in line["spans"]))
                for s in spans:
                    n = len(s["text"].strip())
                    chars += n
                    sizes.append((round(s["size"], 1), n))
                    max_size = max(max_size, s["size"])
                    bold = bold and bool(s["flags"] & 16)
            text = normalize_text("\n".join(lines))
            if text:
                raw_blocks.append({"text": text, "page": pno, "size": max_size, "bold": bold and chars > 0})
        for i, (_, rows) in enumerate(table_regions):  # tables with no overlapping text block
            if i not in emitted_tables:
                raw_blocks.append({"table": rows, "page": pno})

    body = _body_font_size(sizes)
    heading_sizes = sorted(
        {round(b["size"]) for b in raw_blocks if b.get("size", 0) >= body * 1.18}, reverse=True
    )
    blocks: list[Block] = []
    for rb in raw_blocks:
        if "table" in rb:
            rows = rb["table"]
            blocks.append(
                Block(
                    "table",
                    table_to_markdown(rows),
                    rb["page"],
                    meta={"rows": len(rows) - 1, "cols": len(rows[0])},
                )
            )
            continue
        text, size = rb["text"], rb.get("size", 0)
        single_line = "\n" not in text and len(text) < 160
        is_heading = (
            single_line
            and not text.endswith((".", ",", ";"))
            and (
                (body and size >= body * 1.18) or (rb.get("bold") and size >= body * 0.98 and len(text) < 100)
            )
        )
        if is_heading and len(re.sub(r"[^A-Za-z]", "", text)) >= 2:
            lvl = (
                heading_sizes.index(round(size)) + 1
                if round(size) in heading_sizes
                else len(heading_sizes) + 1
            )
            blocks.append(Block("heading", text, rb["page"], level=min(lvl, 4)))
        elif all(_BULLET_RE.match(ln) for ln in text.split("\n") if ln.strip()):
            blocks.append(Block("list", text, rb["page"]))
        else:
            m = {"ocr": True, "ocr_confidence": rb.get("conf")} if rb.get("ocr") else {}
            blocks.append(Block("paragraph", text, rb["page"], meta=m))

    title = (meta.get("title") or "").strip()
    if not title or title.lower() in {"untitled", "microsoft word"} or len(title) < 3:
        first_h = next((b.text for b in blocks if b.kind == "heading"), None)
        title = first_h or PurePath(file_name).stem
    if ocr_pages:
        warnings.append(f"{ocr_pages} page(s) were OCR-processed; OCR text may contain recognition errors.")
    empty = [p.number for p in pages if p.quality.get("empty")]
    if empty:
        warnings.append(f"Empty pages: {', '.join(map(str, empty[:20]))}{'…' if len(empty) > 20 else ''}")
    full = "\n".join(p.text for p in pages)
    return ParsedDocument(
        blocks=blocks,
        pages=pages,
        title=title[:400],
        author=(meta.get("author") or None),
        created_at=_pdf_date(meta.get("creationDate")),
        language=detect_language(full),
        has_pages=True,
        page_unit="page",
        metadata={
            "producer": meta.get("producer"),
            "subject": meta.get("subject"),
            "keywords": meta.get("keywords"),
            "ocr_pages": ocr_pages,
            "scanned": ocr_pages > 0 and ocr_pages >= len(pages) * 0.5,
            "body_font_size": body,
            "tables": sum(1 for b in blocks if b.kind == "table"),
        },
        warnings=warnings,
    )


def _body_font_size(sizes: list[tuple[float, int]]) -> float:
    if not sizes:
        return 0.0
    hist: dict[float, int] = {}
    for s, n in sizes:
        hist[s] = hist.get(s, 0) + n
    return max(hist.items(), key=lambda kv: kv[1])[0]


def _pdfplumber_tables(
    data: bytes, pno: int
) -> list[tuple[tuple[float, float, float, float], list[list[Any]]]]:
    try:
        import pdfplumber

        with pdfplumber.open(io.BytesIO(data)) as pdf:
            page = pdf.pages[pno - 1]
            out = []
            for t in page.find_tables():
                rows = t.extract()
                if rows and len(rows) >= 2:
                    out.append((tuple(t.bbox), rows))
            return out
    except Exception:  # noqa: BLE001
        log.debug("pdfplumber_table_fallback_failed", exc_info=True)
        return []


# ---------------------------------------------------------------- DOCX
def parse_docx(data: bytes, file_name: str) -> ParsedDocument:
    from docx import Document as Docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        d = Docx(io.BytesIO(data))
    except Exception as e:  # noqa: BLE001
        raise ParseError(f"Could not open DOCX: {e}") from e
    blocks: list[Block] = []
    title: str | None = None
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, d)
            text = normalize_text(p.text)
            if not text:
                continue
            style = (p.style.name if p.style is not None else "") or ""
            if style == "Title":
                title = title or text
                blocks.append(Block("heading", text, None, level=1))
            elif style.lower().startswith("heading"):
                lvl = int(re.sub(r"\D", "", style) or 1)
                blocks.append(Block("heading", text, None, level=min(lvl, 4)))
            elif "list" in style.lower() or (p._p.pPr is not None and p._p.pPr.numPr is not None):
                if blocks and blocks[-1].kind == "list":
                    blocks[-1].text += "\n- " + text
                else:
                    blocks.append(Block("list", "- " + text, None))
            else:
                blocks.append(Block("paragraph", text, None))
        elif tag == "tbl":
            t = Table(child, d)
            rows = []
            for r in t.rows:
                cells, prev = [], None
                for c in r.cells:  # merged cells repeat; collapse adjacent duplicates
                    if c._tc is not prev:
                        cells.append(c.text)
                    prev = c._tc
                rows.append(cells)
            if rows:
                blocks.append(Block("table", table_to_markdown(rows), None, meta={"rows": len(rows) - 1}))
    cp = d.core_properties
    full = "\n\n".join(b.text for b in blocks)
    return ParsedDocument(
        blocks=blocks,
        pages=[ParsedPage(1, full, "Document")],
        title=(
            cp.title
            or title
            or next((b.text for b in blocks if b.kind == "heading"), None)
            or PurePath(file_name).stem
        )[:400],
        author=cp.author or None,
        created_at=cp.created.replace(tzinfo=UTC) if cp.created and cp.created.tzinfo is None else cp.created,
        language=detect_language(full),
        page_unit="document",
        metadata={"tables": sum(1 for b in blocks if b.kind == "table"), "subject": cp.subject or None},
    )


# ---------------------------------------------------------------- PPTX
def parse_pptx(data: bytes, file_name: str) -> ParsedDocument:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    try:
        prs = Presentation(io.BytesIO(data))
    except Exception as e:  # noqa: BLE001
        raise ParseError(f"Could not open PPTX: {e}") from e
    blocks: list[Block] = []
    pages: list[ParsedPage] = []
    notes_count = 0

    def walk(shapes, n, title_shape):
        for sh in shapes:
            if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
                yield from walk(sh.shapes, n, title_shape)
                continue
            if title_shape is not None and sh.shape_id == title_shape.shape_id:
                continue
            if getattr(sh, "has_table", False) and sh.has_table:
                rows = [[c.text for c in r.cells] for r in sh.table.rows]
                yield Block("table", table_to_markdown(rows), n, meta={"slide": n})
            elif getattr(sh, "has_text_frame", False) and sh.has_text_frame:
                paras = [p for p in sh.text_frame.paragraphs if "".join(r.text for r in p.runs).strip()]
                if not paras:
                    continue
                lines = ["".join(r.text for r in p.runs).strip() for p in paras]
                if len(lines) > 1:
                    yield Block(
                        "list",
                        "\n".join(("  " * p.level) + "- " + t for p, t in zip(paras, lines, strict=True)),
                        n,
                    )
                else:
                    yield Block("paragraph", lines[0], n)

    for n, slide in enumerate(prs.slides, start=1):
        title_shape = slide.shapes.title
        stitle = (
            normalize_text(title_shape.text) if title_shape is not None and title_shape.has_text_frame else ""
        )
        slide_blocks = [Block("heading", stitle or f"Slide {n}", n, level=2, meta={"slide": n})]
        slide_blocks.extend(walk(slide.shapes, n, title_shape))
        if slide.has_notes_slide:
            notes = normalize_text(
                slide.notes_slide.notes_text_frame.text if slide.notes_slide.notes_text_frame else ""
            )
            if notes:
                notes_count += 1
                slide_blocks.append(
                    Block("notes", f"Speaker notes: {notes}", n, meta={"slide": n, "notes": True})
                )
        blocks.extend(slide_blocks)
        pages.append(ParsedPage(n, "\n\n".join(b.text for b in slide_blocks), stitle or f"Slide {n}"))
    cp = prs.core_properties
    full = "\n".join(p.text for p in pages)
    return ParsedDocument(
        blocks=blocks,
        pages=pages,
        title=(cp.title or (pages[0].label if pages else None) or PurePath(file_name).stem)[:400],
        author=cp.author or None,
        created_at=cp.created.replace(tzinfo=UTC) if cp.created and cp.created.tzinfo is None else cp.created,
        language=detect_language(full),
        has_pages=True,
        page_unit="slide",
        metadata={"slides": len(pages), "slides_with_notes": notes_count},
    )


# ---------------------------------------------------------------- spreadsheets
def _sheet_blocks(name: str, index: int, rows: list[tuple[int, list[Any]]]) -> tuple[list[Block], ParsedPage]:
    rows = [(i, r) for i, r in rows if any(c not in (None, "") for c in r)]
    if not rows:
        return [], ParsedPage(index, "", name, quality={"empty": True})
    # header = first row where at least half the cells are filled
    width = max(len(r) for _, r in rows)
    h_idx = next(
        (k for k, (_, r) in enumerate(rows) if sum(c not in (None, "") for c in r) >= max(1, width // 2)), 0
    )
    header_row, header = (
        rows[h_idx][0],
        [str(c) if c not in (None, "") else f"col{j + 1}" for j, c in enumerate(rows[h_idx][1])],
    )
    data = rows[h_idx + 1 :]
    blocks = [
        Block(
            "paragraph",
            f"Sheet '{name}' contains {len(data)} data rows with columns: {', '.join(header)}.",
            index,
            meta={"sheet": name, "summary": True},
        )
    ]
    for s in range(0, len(data), ROWS_PER_TABLE_BLOCK):
        part = data[s : s + ROWS_PER_TABLE_BLOCK]
        blocks.append(
            Block(
                "table",
                table_to_markdown([r for _, r in part], header=header),
                index,
                meta={
                    "sheet": name,
                    "header": header,
                    "header_row": header_row,
                    "row_start": part[0][0],
                    "row_end": part[-1][0],
                    "rows": [[i, ["" if c is None else str(c) for c in r]] for i, r in part],
                },
            )
        )
    text = table_to_markdown([r for _, r in data], header=header)
    return blocks, ParsedPage(index, text, name, quality={"rows": len(data), "columns": len(header)})


def parse_xlsx(data: bytes, file_name: str) -> ParsedDocument:
    import openpyxl

    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001
        raise ParseError(f"Could not open XLSX: {e}") from e
    blocks: list[Block] = []
    pages: list[ParsedPage] = []
    warnings: list[str] = []
    for idx, ws in enumerate(wb.worksheets, start=1):
        rows = []
        for i, r in enumerate(ws.iter_rows(values_only=True), start=1):
            if i > MAX_SHEET_ROWS:
                warnings.append(f"Sheet '{ws.title}' truncated at {MAX_SHEET_ROWS} rows.")
                break
            rows.append((i, [_fmt_cell(c) for c in r]))
        b, p = _sheet_blocks(ws.title, idx, rows)
        blocks.extend(b)
        pages.append(p)
    props = wb.properties
    wb.close()
    return ParsedDocument(
        blocks=blocks,
        pages=pages,
        title=(props.title or PurePath(file_name).stem)[:400],
        author=props.creator or None,
        created_at=props.created.replace(tzinfo=UTC)
        if props.created and props.created.tzinfo is None
        else props.created,
        language=None,
        has_pages=True,
        page_unit="sheet",
        metadata={"sheets": [p.label for p in pages]},
        warnings=warnings,
    )


def _fmt_cell(c: Any) -> Any:
    if isinstance(c, float) and c.is_integer():
        return int(c)
    if isinstance(c, datetime):
        return c.date().isoformat() if c.hour == c.minute == 0 else c.isoformat(timespec="minutes")
    return c


def parse_csv(data: bytes, file_name: str) -> ParsedDocument:
    text = _decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    rows = []
    for i, r in enumerate(reader, start=1):
        if i > MAX_SHEET_ROWS:
            break
        rows.append((i, r))
    blocks, page = _sheet_blocks(PurePath(file_name).stem, 1, rows)
    return ParsedDocument(
        blocks=blocks,
        pages=[page],
        title=PurePath(file_name).stem,
        has_pages=False,
        page_unit="sheet",
        metadata={"rows": len(rows), "delimiter": getattr(dialect, "delimiter", ",")},
    )


# ---------------------------------------------------------------- text / markdown / html
_TXT_HEADING = re.compile(r"^[A-Z0-9][^.!?;:,]{1,58}$")


def _promote_txt_headings(text: str) -> str:
    """Plain text has no markup; treat short, unpunctuated, title-like lines that start a paragraph block
    (blank line before, text after) as headings so structure-aware chunking can use them."""
    lines = text.split("\n")
    out, seen_first = [], False
    for i, ln in enumerate(lines):
        s = ln.strip()
        prev_blank = i == 0 or not lines[i - 1].strip()
        next_text = i + 1 < len(lines) and lines[i + 1].strip() != ""
        if (
            prev_blank
            and next_text
            and _TXT_HEADING.match(s)
            and len(s.split()) <= 8
            and not _BULLET_RE.match(s)
            and not s.startswith("#")
        ):
            out.append(("# " if not seen_first else "## ") + s)
            seen_first = True
            continue
        out.append(ln)
    return "\n".join(out)


def parse_markdown(data: bytes, file_name: str) -> ParsedDocument:
    text = normalize_text(_decode(data))
    if file_name.lower().endswith(".txt"):
        text = _promote_txt_headings(text)
    blocks: list[Block] = []
    lines = text.split("\n")
    i, para = 0, []

    def flush() -> None:
        if para:
            t = "\n".join(para).strip()
            if t:
                kind = "list" if all(_BULLET_RE.match(ln) for ln in para if ln.strip()) else "paragraph"
                blocks.append(Block(kind, t, None))
            para.clear()

    while i < len(lines):
        ln = lines[i]
        if ln.startswith("```"):
            flush()
            j = i + 1
            while j < len(lines) and not lines[j].startswith("```"):
                j += 1
            blocks.append(Block("code", "\n".join(lines[i : j + 1]), None))
            i = j + 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", ln)
        if m:
            flush()
            blocks.append(Block("heading", m.group(2).strip(), None, level=len(m.group(1))))
        elif ln.strip().startswith("|"):
            flush()
            j = i
            while j < len(lines) and lines[j].strip().startswith("|"):
                j += 1
            blocks.append(Block("table", "\n".join(lines[i:j]), None))
            i = j
            continue
        elif not ln.strip():
            flush()
        else:
            para.append(ln)
        i += 1
    flush()
    title = next((b.text for b in blocks if b.kind == "heading" and b.level == 1), None)
    return ParsedDocument(
        blocks=blocks,
        pages=[ParsedPage(1, text, "Document")],
        title=(title or PurePath(file_name).stem)[:400],
        language=detect_language(text),
        page_unit="document",
    )


_HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0|opacity\s*:\s*0(?:\.0+)?\b"
)


def parse_html(data: bytes, file_name: str) -> ParsedDocument:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(_decode(data), "html.parser")
    warnings: list[str] = []
    for tag in soup(
        ["script", "style", "noscript", "iframe", "object", "embed", "svg", "form", "template", "nav"]
    ):
        tag.decompose()
    hidden = [
        t
        for t in soup.find_all(True)
        if t.attrs is not None
        and (
            t.has_attr("hidden")
            or t.get("aria-hidden") == "true"
            or _HIDDEN_STYLE.search(t.get("style", "") or "")
        )
    ]
    if hidden:
        warnings.append(
            f"Removed {len(hidden)} hidden element(s); hidden text is a common prompt-injection vector."
        )
        for t in hidden:
            t.decompose()
    title = soup.title.get_text(strip=True) if soup.title else None
    body = soup.body or soup
    blocks: list[Block] = []
    wanted = ["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "pre", "table", "blockquote", "dt", "dd"]
    for el in body.find_all(wanted):
        # Each piece of text is emitted once: by its outermost table / pre / list item / blockquote.
        if el.find_parent(["table", "pre"]) is not None:
            continue
        if el.name != "table" and el.find_parent(["li", "blockquote"]) is not None:
            continue
        if el.name == "table":
            rows = [
                [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])] for tr in el.find_all("tr")
            ]
            rows = [r for r in rows if any(r)]
            if rows:
                blocks.append(Block("table", table_to_markdown(rows), None))
            continue
        text = normalize_text(el.get_text(" ", strip=True))
        if not text:
            continue
        if el.name[0] == "h":
            blocks.append(Block("heading", text, None, level=int(el.name[1])))
        elif el.name == "li":
            if blocks and blocks[-1].kind == "list":
                blocks[-1].text += "\n- " + text
            else:
                blocks.append(Block("list", "- " + text, None))
        elif el.name == "pre":
            blocks.append(Block("code", "```\n" + el.get_text() + "\n```", None))
        else:
            blocks.append(Block("paragraph", text, None))
    if not blocks:  # unstructured HTML: fall back to visible text
        text = normalize_text(body.get_text("\n", strip=True))
        blocks = [Block("paragraph", p, None) for p in re.split(r"\n{2,}", text) if p.strip()]
    full = "\n\n".join(b.text for b in blocks)
    return ParsedDocument(
        blocks=blocks,
        pages=[ParsedPage(1, full, "Document")],
        title=(
            title or next((b.text for b in blocks if b.kind == "heading"), None) or PurePath(file_name).stem
        )[:400],
        language=detect_language(full),
        page_unit="document",
        warnings=warnings,
    )


def parse_image(data: bytes, file_name: str) -> ParsedDocument:
    if not ocr_available():
        raise ParseError(
            "Image documents require OCR, but Tesseract is not installed on this worker. "
            "Install it (brew install tesseract / apt-get install tesseract-ocr) or use the Docker worker."
        )
    from PIL import Image

    img = Image.open(io.BytesIO(data))
    img.load()
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    text, conf = ocr_image(img)
    text = normalize_text(text)
    if not text:
        raise ParseError("OCR found no readable text in this image.")
    blocks = [
        Block("paragraph", p.strip(), 1, meta={"ocr": True, "ocr_confidence": conf})
        for p in re.split(r"\n{2,}", text)
        if p.strip()
    ]
    return ParsedDocument(
        blocks=blocks,
        pages=[ParsedPage(1, text, "Image", True, conf, float(img.width), float(img.height))],
        title=PurePath(file_name).stem,
        language=detect_language(text),
        has_pages=True,
        page_unit="page",
        metadata={"ocr": True, "ocr_confidence": conf},
        warnings=["All text was produced by OCR and may contain recognition errors."],
    )


PARSERS: dict[str, Callable[[bytes, str], ParsedDocument]] = {
    "pdf": parse_pdf,
    "docx": parse_docx,
    "pptx": parse_pptx,
    "xlsx": parse_xlsx,
    "csv": parse_csv,
    "txt": parse_markdown,
    "md": parse_markdown,
    "html": parse_html,
    "png": parse_image,
    "jpg": parse_image,
    "tiff": parse_image,
}


def parse_document(file_type: str, data: bytes, file_name: str) -> ParsedDocument:
    parser = PARSERS.get(file_type)
    if parser is None:
        raise ParseError(f"No parser for file type {file_type}")
    doc = parser(data, file_name)
    if not any(b.text.strip() for b in doc.blocks):
        raise ParseError("No extractable text was found in this document.")
    return doc
