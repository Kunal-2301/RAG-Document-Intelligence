"""Deterministic text utilities shared by chunking, citation validation and evaluation."""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from functools import lru_cache

try:
    from py_rust_stemmers import SnowballStemmer  # shipped with fastembed

    _stemmer = SnowballStemmer("english")

    def stem(word: str) -> str:
        return _stemmer.stem_word(word)
except ImportError:  # pragma: no cover

    def stem(word: str) -> str:
        for suf in ("ing", "edly", "ed", "es", "s", "ly"):
            if word.endswith(suf) and len(word) - len(suf) >= 3:
                return word[: -len(suf)]
        return word


STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "being",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "doing",
        "for",
        "from",
        "had",
        "has",
        "have",
        "having",
        "he",
        "her",
        "hers",
        "him",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "itself",
        "me",
        "more",
        "most",
        "my",
        "no",
        "nor",
        "not",
        "of",
        "off",
        "on",
        "once",
        "only",
        "or",
        "other",
        "our",
        "ours",
        "out",
        "over",
        "own",
        "same",
        "she",
        "should",
        "so",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "theirs",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "to",
        "too",
        "under",
        "until",
        "up",
        "very",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "whom",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
        "yours",
        "about",
        "above",
        "after",
        "again",
        "against",
        "all",
        "am",
        "any",
        "because",
        "before",
        "below",
        "between",
        "both",
        "down",
        "during",
        "each",
        "few",
        "further",
        "here",
        "just",
        "now",
        "s",
        "t",
        "don",
        "also",
        "may",
        "might",
        "must",
        "shall",
        "upon",
        "via",
        "per",
        "within",
        "without",
        "please",
        "tell",
        "give",
        "show",
        "list",
        "explain",
        "describe",
    ]
)

_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-\.%$€£']*[A-Za-z0-9%]|[A-Za-z0-9]")
_SENT_RE = re.compile(r"(?<=[.!?])[\"')\]]*\s+(?=[A-Z0-9\"'(\[])")
_CITE_RE = re.compile(r"\[(?:S|s)?(\d{1,3})\]")


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("­", "").replace("﻿", "")
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r"-\n(?=[a-z])", "", text)  # de-hyphenate line breaks
    text = re.sub(r"\n{3,}", "\n\n", text)
    return "\n".join(line.rstrip() for line in text.split("\n")).strip()


def words(text: str) -> list[str]:
    return [w.lower().strip(".'") for w in _WORD_RE.findall(text)]


@lru_cache(maxsize=50000)
def _stem_cached(w: str) -> str:
    return stem(w)


def content_terms(text: str) -> list[str]:
    """Lowercased, stemmed, stop-word-free terms (numbers kept verbatim)."""
    out = []
    for w in words(text):
        if not w or w in STOPWORDS:
            continue
        out.append(w if any(c.isdigit() for c in w) else _stem_cached(w))
    return out


def estimate_tokens(text: str) -> int:
    """Fast token estimate (~4 chars/token for English, word-based floor). Used for budgeting only."""
    if not text:
        return 0
    return max(math.ceil(len(text) / 4), math.ceil(len(text.split()) * 1.25))


def split_sentences(text: str) -> list[str]:
    parts: list[str] = []
    for block in re.split(r"\n{2,}", text):
        block = block.strip()
        if not block:
            continue
        if block.startswith(("|", "- ", "* ")) or re.match(r"^\d+\.\s", block):
            parts.extend(line.strip() for line in block.split("\n") if line.strip())
            continue
        parts.extend(s.strip() for s in _SENT_RE.split(block.replace("\n", " ")) if s.strip())
    return parts


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def term_overlap(claim: str, evidence: str) -> float:
    """Fraction of the claim's content terms that occur in the evidence (0..1)."""
    claim_terms = set(content_terms(_CITE_RE.sub("", claim)))
    if not claim_terms:
        return 0.0
    ev = set(content_terms(evidence))
    return len(claim_terms & ev) / len(claim_terms)


def numbers_in(text: str) -> set[str]:
    return {n.replace(",", "") for n in re.findall(r"(?<![A-Za-z])\d[\d,]*(?:\.\d+)?%?", text)}


def truncate(text: str, max_chars: int) -> str:
    return text if len(text) <= max_chars else text[: max_chars - 1].rstrip() + "…"
