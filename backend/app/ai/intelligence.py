"""Deterministic document-intelligence utilities (no LLM required): date/entity extraction, keywords,
extractive summarisation, action items and structural diffing. LLM workflows build on top of these and
fall back to them when no provider is configured."""

from __future__ import annotations

import difflib
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np

from app.ai.text import STOPWORDS, content_terms, numbers_in, split_sentences, term_overlap, truncate

MONTHS = {
    m: i
    for i, m in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ],
        start=1,
    )
}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
_M = r"(January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?"
DATE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("iso", re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")),
    ("dmy", re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+{_M}\s+(\d{{4}})\b", re.I)),
    ("mdy", re.compile(rf"\b{_M}\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I)),
    ("my", re.compile(rf"\b{_M}\s+(\d{{4}})\b", re.I)),
    ("quarter", re.compile(r"\b(Q[1-4])\s*(\d{4})\b|\b(\d{4})-(Q[1-4])\b", re.I)),
    ("half", re.compile(r"\b(first|second) half of (\d{4})\b|\bH([12])\s*(\d{4})\b", re.I)),
]


@dataclass
class DateMention:
    text: str
    sort_key: date
    precision: str  # day | month | quarter | half | year
    start: int
    end: int


def find_dates(text: str) -> list[DateMention]:
    found: list[DateMention] = []
    taken: list[tuple[int, int]] = []

    def free(a: int, b: int) -> bool:
        return all(b <= x or a >= y for x, y in taken)

    for kind, pat in DATE_PATTERNS:
        for m in pat.finditer(text):
            if not free(m.start(), m.end()):
                continue
            try:
                g = m.groups()
                if kind == "iso":
                    d, prec = date(int(g[0]), int(g[1]), int(g[2])), "day"
                elif kind == "dmy":
                    d, prec = date(int(g[2]), MONTHS[g[1].lower()[:3]], int(g[0])), "day"
                elif kind == "mdy":
                    d, prec = date(int(g[2]), MONTHS[g[0].lower()[:3]], int(g[1])), "day"
                elif kind == "my":
                    d, prec = date(int(g[1]), MONTHS[g[0].lower()[:3]], 1), "month"
                elif kind == "quarter":
                    q, y = (g[0], g[1]) if g[0] else (g[3], g[2])
                    d, prec = date(int(y), (int(q[1]) - 1) * 3 + 1, 1), "quarter"
                else:
                    which, y = (g[0], g[1]) if g[0] else ("first" if g[2] == "1" else "second", g[3])
                    d, prec = date(int(y), 1 if which.lower() == "first" else 7, 1), "half"
            except (ValueError, KeyError, TypeError):
                continue
            if not 1900 <= d.year <= 2200:
                continue
            taken.append((m.start(), m.end()))
            found.append(DateMention(m.group(0), d, prec, m.start(), m.end()))
    return sorted(found, key=lambda x: x.start)


_MONEY = re.compile(
    r"(?:[$€£]\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:million|billion|thousand|[MBK]))?|\d[\d,]*(?:\.\d+)?\s?(?:USD|EUR|GBP|dollars|euros))",
    re.I,
)
_PERCENT = re.compile(r"\b\d+(?:\.\d+)?\s?%")
_DURATION = re.compile(r"\b\d+[\s-](?:business\s)?(?:day|week|month|year)s?\b", re.I)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")
_PROPER = re.compile(
    r"\b(?:[A-Z][a-z]+(?:\s+(?:[A-Z][a-z]+|of|and|&|B\.V\.|Inc\.|Ltd\.?|GmbH)){0,4}\s+(?:Robotics|Group|Sensors|Optics|Logistics|Health|Fulfilment|Hospital|Inc\.|Ltd\.?|LLC|GmbH|B\.V\.|Corporation|Company|Bank|University))\b"
)
_PERSON = re.compile(
    r"\b([A-Z][a-z]+ (?:[A-Z]\. )?[A-Z][a-z]+)(?= \((?:CEO|CFO|CTO|COO|VP|Head|Director)| \w*,? (?:said|asked|reported|will|thanks))"
)


def extract_entities(text: str) -> dict[str, list[str]]:
    def uniq(xs):
        return list(dict.fromkeys(x.strip() for x in xs))[:40]

    return {
        "dates": uniq(d.text for d in find_dates(text)),
        "money": uniq(_MONEY.findall(text)),
        "percentages": uniq(_PERCENT.findall(text)),
        "durations": uniq(_DURATION.findall(text)),
        "organizations": uniq(_PROPER.findall(text)),
        "people": uniq(_PERSON.findall(text)),
        "emails": uniq(_EMAIL.findall(text)),
    }


def keywords(
    doc_texts: list[str], background: list[str] | None = None, k: int = 15
) -> list[tuple[str, float]]:
    """TF-IDF keywords of a document against a background corpus (other docs in the KB)."""
    tf = Counter(t for txt in doc_texts for t in content_terms(txt) if len(t) > 2 and not t.isdigit())
    bg_docs = [set(content_terms(b)) for b in (background or [])]
    n = len(bg_docs) + 1
    scored = []
    for term, c in tf.items():
        df = 1 + sum(1 for b in bg_docs if term in b)
        scored.append((term, c * math.log((n + 1) / df)))
    return sorted(scored, key=lambda x: -x[1])[:k]


# ---------------------------------------------------------------------------------------- summaries
@dataclass
class Sent:
    text: str
    chunk_id: str
    order: int
    section: str | None = None
    page: int | None = None
    score: float = 0.0
    extra: dict[str, Any] = field(default_factory=dict)


def sentences_from_chunks(chunks: list[dict]) -> list[Sent]:
    out: list[Sent] = []
    for c in chunks:
        if c["content"].lstrip().startswith("|"):
            continue
        for s in split_sentences(c["content"]):
            if 6 <= len(s.split()) <= 80 and "DEMO DATA" not in s:
                out.append(Sent(s.strip(), c["id"], len(out), c.get("section"), c.get("page")))
    return out


def extractive_summary(chunks: list[dict], embed, n: int = 5, query: str | None = None) -> list[Sent]:
    """Centroid-based extractive summary with redundancy removal (MMR) and a mild lead/number bonus."""
    sents = sentences_from_chunks(chunks)
    if not sents:
        return []
    vecs = np.asarray(embed([s.text for s in sents]), dtype=np.float32)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-9
    target = vecs.mean(axis=0)
    if query:
        qv = np.asarray(embed([query])[0], dtype=np.float32)
        target = 0.5 * target + 0.5 * qv / (np.linalg.norm(qv) + 1e-9)
    target /= np.linalg.norm(target) + 1e-9
    rel = vecs @ target
    for i, s in enumerate(sents):
        s.score = float(rel[i]) + (0.05 if numbers_in(s.text) else 0) + (0.03 if s.order < 3 else 0)
    chosen: list[int] = []
    pool = list(range(len(sents)))
    while pool and len(chosen) < n:
        best = max(
            pool,
            key=lambda i: (
                0.75 * sents[i].score - 0.25 * max((float(vecs[i] @ vecs[j]) for j in chosen), default=0)
            ),
        )
        chosen.append(best)
        pool.remove(best)
    return [sents[i] for i in sorted(chosen)]


_ACTION = re.compile(
    r"(?:^|\b)(?:action items?|todo|to-do|next steps?)\b|^\s*[-*•]\s*[A-Z][a-z]+:\s|\b(?:will|must|should|needs? to|to)\s+(?:send|deliver|prepare|submit|review|complete|propose|provide|schedule|follow up|finali[sz]e|contact)\b",
    re.I | re.M,
)


def action_items(chunks: list[dict]) -> list[Sent]:
    out = []
    for c in chunks:
        for line in re.split(r"\n+|(?<=[.!?])\s+", c["content"]):
            line = line.strip()
            if (
                len(line.split()) >= 4
                and _ACTION.search(line)
                and not line.lower().startswith("action items")
            ):
                out.append(
                    Sent(
                        line.lstrip("-*• "),
                        c["id"],
                        len(out),
                        c.get("section"),
                        c.get("page"),
                        extra={"due": [d.text for d in find_dates(line)]},
                    )
                )
    return out[:30]


# ---------------------------------------------------------------------------------------- diffing
def _norm(s: str) -> str:
    return re.sub(r"^\s*\d+[.)]\s*", "", (s or "").strip()).lower()


def align_sections(a: list[dict], b: list[dict]) -> list[tuple[dict | None, dict | None, float]]:
    """Align chunks of document A and B: heading similarity first, then content overlap."""
    pairs: list[tuple[dict | None, dict | None, float]] = []
    used_b: set[int] = set()
    for ca in a:
        best, best_s = None, 0.0
        for j, cb in enumerate(b):
            if j in used_b:
                continue
            head = (
                difflib.SequenceMatcher(
                    None, _norm(ca.get("section") or ""), _norm(cb.get("section") or "")
                ).ratio()
                if ca.get("section") and cb.get("section")
                else 0.0
            )
            body = 0.5 * (
                term_overlap(ca["content"], cb["content"]) + term_overlap(cb["content"], ca["content"])
            )
            s = 0.55 * head + 0.45 * body if head else body
            if s > best_s:
                best, best_s = j, s
        if best is not None and best_s >= 0.35:
            used_b.add(best)
            pairs.append((ca, b[best], round(best_s, 3)))
        else:
            pairs.append((ca, None, 0.0))
    for j, cb in enumerate(b):
        if j not in used_b:
            pairs.append((None, cb, 0.0))
    return pairs


_TOKEN = re.compile(r"\$?\d[\d,]*(?:\.\d+)?%?|\w+|[^\w\s]")


def diff_text(a: str, b: str) -> dict[str, Any]:
    """Token-level diff with typed change detection (numbers, dates, durations, removed/added text)."""
    ta, tb = _TOKEN.findall(a), _TOKEN.findall(b)
    sm = difflib.SequenceMatcher(None, ta, tb, autojunk=False)
    changes = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        before, after = " ".join(ta[i1:i2]), " ".join(tb[j1:j2])
        ctx = " ".join(ta[max(0, i1 - 6) : i1])
        kind = "text"
        if numbers_in(before) or numbers_in(after):
            kind = "number"
        if find_dates(before) or find_dates(after):
            kind = "date"
        long_span = max(len(before.split()), len(after.split())) > 6
        if op == "delete":
            kind = "removed" if kind == "text" or long_span else kind
        elif op == "insert":
            kind = "added" if kind == "text" or long_span else kind
        elif long_span and kind == "number":
            kind = "text"
        changes.append(
            {"type": kind, "op": op, "before": _detok(before), "after": _detok(after), "context": _detok(ctx)}
        )
    return {"similarity": round(sm.ratio(), 3), "changes": changes}


def _detok(s: str) -> str:
    return re.sub(r"\s+([.,;:!?%)\]'])", r"\1", re.sub(r"([($\[])\s+", r"\1", s)).replace(" ' ", "'").strip()


def compare_chunks(doc_a: list[dict], doc_b: list[dict]) -> dict[str, Any]:
    pairs = align_sections(doc_a, doc_b)
    aligned, missing, added, changes = [], [], [], []
    for ca, cb, score in pairs:
        if ca and cb:
            d = diff_text(ca["content"], cb["content"])
            aligned.append(
                {
                    "a": _brief(ca),
                    "b": _brief(cb),
                    "alignment": score,
                    "similarity": d["similarity"],
                    "changes": d["changes"][:25],
                }
            )
            for ch in d["changes"]:
                changes.append(
                    {
                        **ch,
                        "section": ca.get("section") or cb.get("section"),
                        "a_chunk": ca["id"],
                        "b_chunk": cb["id"],
                    }
                )
        elif ca:
            missing.append(_brief(ca))
        else:
            added.append(_brief(cb))
    counts = Counter(c["type"] for c in changes)
    sims = [p["similarity"] for p in aligned]
    return {
        "aligned_sections": aligned,
        "only_in_a": missing,
        "only_in_b": added,
        "changes": changes[:200],
        "change_counts": dict(counts),
        "overall_similarity": round(sum(sims) / len(sims), 3) if sims else 0.0,
        "identical_sections": sum(1 for s in sims if s >= 0.999),
    }


def _brief(c: dict) -> dict:
    return {
        "chunk_id": c["id"],
        "section": c.get("section"),
        "page": c.get("page"),
        "content": truncate(c["content"], 1500),
    }


def top_terms(text: str, k: int = 8) -> list[str]:
    c = Counter(t for t in content_terms(text) if len(t) > 3 and t not in STOPWORDS and not t.isdigit())
    return [t for t, _ in c.most_common(k)]
