from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

STOPWORDS = frozenset({
    "a", "after", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does",
    "for", "from", "how", "in", "is", "it", "of", "on", "or", "our", "per",
    "the", "their", "to", "us", "we", "what", "who", "with", "you", "your",
})
_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9/]*[a-z0-9]|[a-z0-9]+")


def load_glossary(path: Path) -> dict[str, dict[str, str]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {
        "ja_to_en": dict(data.get("ja_to_en") or {}),
        "en_synonyms": dict(data.get("en_synonyms") or {}),
    }


def _stem(word: str) -> str:
    if len(word) <= 3:
        return word
    if word.endswith(("ies", "ied")) and len(word) > 4:
        return word[:-3] + "y"
    for suffix in ("ation", "ment", "ing", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def tokenize(text: str) -> list[str]:
    raw = _TOKEN_RE.findall(text.lower())
    return [_stem(tok) for tok in raw if len(tok) > 1 and tok not in STOPWORDS]


def expand_query(query: str, glossary: dict[str, dict[str, str]]) -> str:
    ja_hits = [en for ja, en in glossary.get("ja_to_en", {}).items() if ja in query]
    expanded = f"{query} {' '.join(ja_hits)}" if ja_hits else query
    lowered = expanded.lower()
    syn_hits = [val for key, val in glossary.get("en_synonyms", {}).items() if key in lowered]
    return f"{expanded} {' '.join(syn_hits)}" if syn_hits else expanded


class BM25Index:
    def __init__(
        self,
        entries: list[dict[str, Any]],
        glossary: dict[str, dict[str, str]] | None = None,
        k1: float = 1.5,
        b: float = 0.75,
    ) -> None:
        self.entries = entries
        self.glossary = glossary or {}
        self.k1 = k1
        self.b = b
        self._docs = [tokenize(f"{e['topic']} {e['statement']}") for e in entries]
        self._tfs = [Counter(doc) for doc in self._docs]
        self._df = Counter(tok for doc in self._docs for tok in set(doc))
        self._avgdl = (sum(len(doc) for doc in self._docs) / len(self._docs)) if self._docs else 1.0

    def _score(self, q_tokens: list[str], idx: int) -> float:
        tf = self._tfs[idx]
        dl = len(self._docs[idx])
        n_docs = len(self._docs)
        score = 0.0
        for tok in q_tokens:
            freq = tf.get(tok, 0)
            if not freq:
                continue
            idf = math.log((n_docs - self._df[tok] + 0.5) / (self._df[tok] + 0.5) + 1.0)
            denom = freq + self.k1 * (1.0 - self.b + self.b * dl / self._avgdl)
            score += idf * freq * (self.k1 + 1.0) / denom
        return score

    def search(self, query: str, top_k: int = 3) -> list[tuple[float, dict[str, Any]]]:
        q_tokens = tokenize(expand_query(query, self.glossary))
        scored = [(self._score(q_tokens, i), entry) for i, entry in enumerate(self.entries)]
        ranked = sorted(((s, e) for s, e in scored if s > 0.0), key=lambda x: (-x[0], x[1]["id"]))
        return ranked[:top_k]
