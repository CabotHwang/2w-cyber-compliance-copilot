from __future__ import annotations
import re, unicodedata
from datetime import date
from typing import Any

DEFAULT_RUN_DATE = date(2026, 12, 17)
_CITE_RE = re.compile(r"\[([A-Z]\d+)\]")
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
_SENT_SPLIT_RE = re.compile(r"(?:[.!?]+(?=\s|$|\[[A-Z]\d+\])|[。！？]+|\n+)")
# A citation directly after a terminator attaches to the previous sentence only before newline or end of text.
_TRAIL_CITE_RE = re.compile(r"([.。!?！？])((?:[ \t]*\[[A-Z]\d+\])+)(?=[ \t]*(?:\n|$))")


def verify_citations(cited_ids: list[str], library: dict[str, dict[str, Any]], run_date: date = DEFAULT_RUN_DATE) -> list[str]:
    flags: list[str] = []
    for cid in cited_ids:
        entry = library.get(cid)
        if entry and entry.get("valid_until") and date.fromisoformat(str(entry["valid_until"])) < run_date:
            flags.append(f"evidence_expired:{cid}")
    return flags


def unsupported_numbers(draft: str, cited_entries: list[dict[str, Any]]) -> list[str]:
    allowed_text = " ".join(str(e.get("statement") or "") for e in cited_entries)
    allowed_nums = set(_NUM_RE.findall(unicodedata.normalize("NFKC", allowed_text)))
    clean = _CITE_RE.sub("", unicodedata.normalize("NFKC", draft))
    evidences = sorted(
        {t for e in cited_entries if e.get("evidence") for t in unicodedata.normalize("NFKC", str(e["evidence"])).split() if any(c.isdigit() for c in t)},
        key=len,
        reverse=True,
    )
    for ev in evidences:
        clean = clean.replace(ev, "")
    return list(dict.fromkeys(n for n in _NUM_RE.findall(clean) if n not in allowed_nums))


def _split_sentences(draft: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT_RE.split(_TRAIL_CITE_RE.sub(r"\2\1", draft)) if s.strip()]


def check_draft(draft: str, cited_entries: list[dict[str, Any]]) -> list[str]:
    allowed_ids = {str(e["id"]) for e in cited_entries}
    cites = list(dict.fromkeys(_CITE_RE.findall(draft)))
    flags = ["no_citation"] if not cites else [f"uncited_id:{c}" for c in cites if c not in allowed_ids]
    if cites and any(not _CITE_RE.search(s) for s in _split_sentences(draft)):
        flags.append("uncited_sentence")
    if "御社" in draft or "貴社" in draft:
        flags.append("party_confusion")
    flags.extend(f"unsupported_number:{n}" for n in unsupported_numbers(draft, cited_entries))
    return flags
