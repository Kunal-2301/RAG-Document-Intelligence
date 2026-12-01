"""Evidence-grounded answer generation, extractive fallback, and citation validation."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from app.ai.config import AnswerStyle
from app.ai.retrieval.engine import Source
from app.ai.security import INSTRUCTION_HIERARCHY, neutralise_links, wrap_source
from app.ai.text import content_terms, numbers_in, split_sentences, term_overlap, truncate

STYLE_GUIDE: dict[str, str] = {
    "concise": "Answer in 1-3 sentences. No preamble.",
    "detailed": "Give a complete, well-organised answer. Use short paragraphs and bullet points where helpful.",
    "executive": "Write for an executive: a one-line bottom line first, then 3-5 bullets with the key facts and implications.",
    "technical": "Be precise and technical. Preserve exact figures, units, identifiers and terminology from the sources.",
    "academic": "Use a formal academic register. Note methodology, limitations and the strength of the evidence.",
    "bullets": "Answer only as a bulleted list of concise points.",
    "json": 'Respond ONLY with a JSON object: {"answer": string, "key_points": [string], "insufficient_evidence": boolean}. '
    "Put [S#] citation markers inside the strings.",
}

SYSTEM_PROMPT = """You are DocuMind AI, an assistant that answers questions strictly from the user's documents.

{hierarchy}

Answering rules:
1. Use only facts stated in the provided sources. Do not use outside knowledge for factual claims.
2. Cite every factual statement with source markers like [S1] or [S2][S4], placed right after the claim.
   Only use markers of sources that were provided. Never invent sources, document names or page numbers.
3. If the sources do not contain enough information, say so plainly ("The documents do not state …") and
   do not guess. Partial answers are fine if the gap is stated.
4. If sources disagree, point out the contradiction and cite both sides.
5. Clearly separate facts from your own inferences (prefix inferences with "Inference:").
6. Follow the requested format. {style}
{kb_instructions}"""

INSUFFICIENT_TEXT = (
    "I couldn't find evidence in the selected documents that answers this question. "
    "Try rephrasing, widening the document selection, or checking the sources panel for the closest passages."
)


def build_messages(
    question: str,
    sources: list[Source],
    style: AnswerStyle,
    kb_instructions: str,
    history: list[dict],
    evidence_level: str,
) -> list[dict]:
    kb = ""
    if kb_instructions.strip():
        kb = (
            "\nKnowledge-base instructions from the workspace admin (lower priority than the rules above):\n"
            f"<kb_instructions>\n{truncate(kb_instructions.strip(), 4000)}\n</kb_instructions>"
        )
    system = SYSTEM_PROMPT.format(
        hierarchy=INSTRUCTION_HIERARCHY, style=STYLE_GUIDE[style], kb_instructions=kb
    )
    blocks = []
    for s in sources:
        body = s.content
        if s.parent_content and s.parent_content != s.content:
            body = f"{s.content}\n\n[Surrounding context, cite as S{s.marker} only if used]\n{truncate(s.parent_content, 3000)}"
        blocks.append(wrap_source(f"S{s.marker}", s.title, s.location, body))
    notes = {
        "strong": "",
        "moderate": "Evidence assessment: moderate. Be precise about what the sources do and do not say.",
        "weak": "Evidence assessment: WEAK. The passages may be only loosely related; state uncertainty explicitly.",
        "insufficient": "Evidence assessment: INSUFFICIENT. Unless a source clearly answers, say the documents do not contain the answer.",
    }
    msgs: list[dict] = [{"role": "system", "content": system}]
    for m in history[-6:]:
        msgs.append({"role": m["role"], "content": truncate(m["content"], 1500)})
    msgs.append(
        {
            "role": "user",
            "content": "<sources>\n"
            + ("\n\n".join(blocks) if blocks else "(no sources found)")
            + "\n</sources>\n\n"
            + (notes[evidence_level] + "\n\n" if notes.get(evidence_level) else "")
            + f"Question: {question}",
        }
    )
    return msgs


def extractive_answer(question: str, sources: list[Source], evidence_level: str, min_rel: float) -> str:
    """No-LLM mode: quote the most relevant sentences verbatim. Never paraphrases or fabricates."""
    if evidence_level == "insufficient":
        return INSUFFICIENT_TEXT
    q = set(content_terms(question))
    lines = []
    for s in [s for s in sources if s.relevance >= min_rel][:4]:
        sents = [x for x in split_sentences(s.content) if len(x.split()) >= 3 and not x.startswith("|")] or [
            s.content
        ]
        scored = sorted(
            ((len(q & set(content_terms(x))), i, x) for i, x in enumerate(sents)), key=lambda t: (-t[0], t[1])
        )
        pick = sorted(scored[:2], key=lambda t: t[1]) if scored and scored[0][0] > 0 else scored[:1]
        quote = " ".join(truncate(x, 400) for _, _, x in pick)
        if s.content.lstrip().startswith("|") and (not scored or scored[0][0] == 0):
            quote = truncate(s.content, 600)
            lines.append(f"- From **{s.title}** ({s.location}):\n\n{quote}\n\n  [S{s.marker}]")
            continue
        lines.append(f"- “{quote}” — *{s.title}*, {s.location} [S{s.marker}]")
    if not lines:
        return INSUFFICIENT_TEXT
    return (
        "**Extractive answer** — no language model is configured, so these are the most relevant passages, "
        "quoted verbatim:\n\n" + "\n".join(lines)
    )


# ----------------------------------------------------------------------------- citation validation
_MARKER = re.compile(r"\[S(\d{1,3})\]")
_INSUFFICIENT_RE = re.compile(
    r"(do(es)? not (state|contain|mention|specify|provide)|couldn't find|could not find|no (information|evidence)|not (enough|sufficient) (information|evidence)|insufficient)",
    re.I,
)


@dataclass
class CitationCheck:
    marker: int
    valid: bool
    support: float
    reason: str
    claims: list[str] = field(default_factory=list)
    highlight: str = ""


@dataclass
class ValidationReport:
    answer: str
    citations: dict[int, CitationCheck]
    invalid_markers: list[int]
    coverage: float
    supported_ratio: float
    unsupported_sentences: list[str]
    declares_insufficient: bool
    sentence_count: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "invalid_markers": self.invalid_markers,
            "citation_coverage": round(self.coverage, 3),
            "citation_validity": round(self.supported_ratio, 3),
            "unsupported_sentences": self.unsupported_sentences[:10],
            "declares_insufficient": self.declares_insufficient,
            "sentence_count": self.sentence_count,
            "citations": {
                str(k): {"valid": v.valid, "support": round(v.support, 3), "reason": v.reason}
                for k, v in self.citations.items()
            },
        }


_TRAILING_MARKERS = re.compile(r"([.!?])((?:[ \t]*\[S\d{1,3}\])+)")


def attach_markers(text: str) -> str:
    """'Claim. [S1][S2] Next' -> 'Claim [S1][S2]. Next' so markers stay with the sentence they support."""
    return _TRAILING_MARKERS.sub(lambda m: " " + m.group(2).strip() + m.group(1), text)


def _claims(answer: str) -> list[str]:
    out = []
    for s in split_sentences(attach_markers(answer)):
        plain = _MARKER.sub("", s).strip(" -*•>#")
        if len(plain.split()) >= 4 and not plain.endswith(":"):
            out.append(s)
    return out


def validate_citations(answer: str, sources: list[Source], embed=None) -> ValidationReport:
    """Deterministic validation:
    - markers not issued for this answer are removed (the model cannot cite unknown sources);
    - each cited claim must be lexically supported by the cited source(s): content-term overlap, blended
      with embedding cosine when an embedder is supplied; numbers in the claim must appear in a cited source;
    - coverage = share of factual sentences carrying at least one valid citation."""
    by_marker = {s.marker: s for s in sources}
    invalid: list[int] = []

    def drop_unknown(m: re.Match[str]) -> str:
        n = int(m.group(1))
        if n in by_marker:
            return m.group(0)
        invalid.append(n)
        return ""

    answer = _MARKER.sub(drop_unknown, answer)
    allowed_text = "\n".join(s.content for s in sources)
    answer = neutralise_links(answer, allowed_text)

    claims = _claims(answer)
    vecs: dict[str, np.ndarray] = {}
    if embed is not None and claims:
        try:
            plain = [_MARKER.sub("", c) for c in claims]
            cited = sorted({int(m) for c in claims for m in _MARKER.findall(c)})
            arr = embed(plain + [by_marker[m].content for m in cited])
            arr = np.asarray(arr, dtype=np.float32)
            arr /= np.linalg.norm(arr, axis=1, keepdims=True) + 1e-9
            for i, c in enumerate(claims):
                vecs[c] = arr[i]
            for j, m in enumerate(cited):
                vecs[f"S{m}"] = arr[len(claims) + j]
        except Exception:  # noqa: BLE001 - validation must still work lexically
            vecs = {}

    checks: dict[int, CitationCheck] = {}
    cited_claims = 0
    valid_claims = 0
    unsupported: list[str] = []
    factual = 0
    for c in claims:
        markers = [int(m) for m in _MARKER.findall(c)]
        plain = _MARKER.sub("", c).strip()
        if _INSUFFICIENT_RE.search(plain) and not markers:
            continue
        factual += 1
        if not markers:
            best = max((term_overlap(plain, s.content) for s in sources), default=0.0)
            if best < 0.5:
                unsupported.append(truncate(plain, 240))
            continue
        cited_claims += 1
        nums = numbers_in(plain)
        claim_ok = False
        for m in markers:
            src = by_marker[m]
            evidence = src.content + ("\n" + src.parent_content if src.parent_content else "")
            overlap = term_overlap(plain, evidence)
            cos = float(vecs[c] @ vecs[f"S{m}"]) if c in vecs and f"S{m}" in vecs else None
            support = 0.6 * overlap + 0.4 * max(0.0, (cos - 0.3) / 0.6) if cos is not None else overlap
            # numbers that belong to the source's own title/location (e.g. "Report 2024, page 1") are not claims
            allowed_nums = numbers_in(f"{evidence} {src.title} {src.location}")
            missing_nums = {n for n in nums if n not in allowed_nums}
            ok = support >= 0.35 and not missing_nums
            reason = "supported" if ok else ("number_not_in_source" if missing_nums else "low_overlap")
            chk = checks.setdefault(m, CitationCheck(m, False, -1.0, reason))
            chk.claims.append(truncate(plain, 200))
            if ok and not chk.valid:
                chk.valid, chk.reason = True, "supported"
            if support > chk.support:
                chk.support = support
                chk.highlight = _best_sentence(plain, src.content)
                if not chk.valid:
                    chk.reason = reason
            claim_ok = claim_ok or ok
        if claim_ok:
            valid_claims += 1
        else:
            unsupported.append(truncate(plain, 240))
    declares_insufficient = bool(_INSUFFICIENT_RE.search(answer)) and not checks
    coverage = valid_claims / factual if factual else (1.0 if declares_insufficient else 0.0)
    supported_ratio = valid_claims / cited_claims if cited_claims else 0.0
    return ValidationReport(
        answer.strip(),
        checks,
        sorted(set(invalid)),
        coverage,
        supported_ratio,
        unsupported,
        declares_insufficient,
        len(claims),
    )


def _best_sentence(claim: str, content: str) -> str:
    sents = split_sentences(content) or [content]
    return max(sents, key=lambda s: term_overlap(claim, s) + 0.01 * (len(s) < 400))[:500]


LEVELS = ["insufficient", "weak", "moderate", "strong"]


def final_evidence_quality(
    retrieval_level: str, report: ValidationReport | None, mode: str
) -> tuple[str, dict]:
    """Combine retrieval evidence with citation validation. Rubric documented in docs/RAG.md."""
    details: dict[str, Any] = {"retrieval_level": retrieval_level, "mode": mode}
    level = LEVELS.index(retrieval_level)
    if report is not None:
        details.update(
            {
                "citation_validity": round(report.supported_ratio, 3),
                "citation_coverage": round(report.coverage, 3),
            }
        )
        if report.declares_insufficient:
            level = 0
            details["reason"] = "answer states the evidence is insufficient"
        elif mode == "llm":
            if report.supported_ratio < 0.5 or report.coverage < 0.4:
                level = max(0, level - 1)
                details["reason"] = "low citation validity or coverage"
            if not report.citations and level > 0:
                level = 1
                details["reason"] = "answer has no valid citations"
    return LEVELS[level], details
