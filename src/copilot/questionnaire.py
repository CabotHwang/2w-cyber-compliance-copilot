from __future__ import annotations
import json, re, unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
import openpyxl, yaml
from copilot.llm import Drafter, StubDrafter
from copilot.retrieval import BM25Index, load_glossary
from copilot.verify import DEFAULT_RUN_DATE, check_draft, verify_citations

# Tuned once against the 16-question golden set (lowest in-library Q09 = 2.21, out-of-library Q16 = 0.0).
BM25_MIN_SCORE = 1.5
BM25_REL_CUT = 0.60
DRAFT_DISPOSITIONS = frozenset({"Yes", "Partial", "Not applicable"})

_CITE_RE = re.compile(r"\[([A-Z]\d+)\]")
_HW_SPECIFIC_RE = re.compile(r"\b(?:hsm|secure\s+boot)\b|セキュアブート", re.IGNORECASE)
_PROJECT_SPECIFIC_RE = re.compile(
    r'\bour (?:model|vehicle|project)\b|\byou or us\b|"Project\b[^"]*"|当社の.+?向け|(?:貴社|御社)ですか[、,\s]*当社ですか',
    re.IGNORECASE,
)
_QTY_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:(hours?|days?|years?)\b|(時間|日間?|年間?))", re.IGNORECASE)
_UNIT_MAP = {
    "hour": "hour", "hours": "hour", "時間": "hour",
    "day": "day", "days": "day", "日": "day", "日間": "day",
    "year": "year", "years": "year", "年": "year", "年間": "year",
}


@dataclass(frozen=True)
class QuestionDecision:
    disposition: str
    retrieved_ids: tuple[str, ...]
    cited_entries: tuple[dict[str, Any], ...]
    flags: tuple[str, ...]


def detect_project_specific(question: str) -> str | None:
    if _HW_SPECIFIC_RE.search(question):
        return "A20"
    if _PROJECT_SPECIFIC_RE.search(question):
        return "A19"
    return None


def _is_expired(entry: dict[str, Any], run_date: date) -> bool:
    return bool(entry.get("valid_until") and date.fromisoformat(str(entry["valid_until"])) < run_date)


def _format_expired_flag(flag: str, library: dict[str, dict[str, Any]]) -> str:
    if not flag.startswith("evidence_expired:"):
        return flag
    cid = flag.split(":", 1)[1]
    valid_until = library.get(cid, {}).get("valid_until")
    return f"{flag} (valid until {valid_until})" if valid_until else flag


def _extract_quantities(text: str) -> list[tuple[str, str, str]]:
    norm = unicodedata.normalize("NFKC", text)
    return [
        (m.group(0).strip(), m.group(1), _UNIT_MAP[(m.group(2) or m.group(3)).lower()])
        for m in _QTY_RE.finditer(norm)
    ]


def _condition_mismatches(question: str, entries: list[dict[str, Any]]) -> list[str]:
    q_qtys = _extract_quantities(question)
    if not q_qtys:
        return []
    stmt_qtys = {(n, u) for e in entries for _, n, u in _extract_quantities(str(e.get("statement") or ""))}
    return list(dict.fromkeys(f"condition_mismatch:{raw}" for raw, n, u in q_qtys if (n, u) not in stmt_qtys))


def decide_question(question: str, index: BM25Index, library: dict[str, dict[str, Any]], run_date: date = DEFAULT_RUN_DATE) -> QuestionDecision:
    hits = index.search(question, top_k=3)
    retrieved_ids = tuple(e["id"] for _, e in hits)
    escalate_id = detect_project_specific(question)
    if escalate_id is not None:
        return QuestionDecision("Escalate", retrieved_ids, (library[escalate_id],), ())

    if not hits or hits[0][0] < BM25_MIN_SCORE:
        return QuestionDecision("Abstain", retrieved_ids, (), ())

    best = hits[0][0]
    selected = [e for score, e in hits if score >= best * BM25_REL_CUT][:3]
    raw_flags = verify_citations([e["id"] for e in selected], library, run_date)
    expired = {f.split(":", 1)[1] for f in raw_flags if f.startswith("evidence_expired:")}
    flags = [_format_expired_flag(f, library) for f in raw_flags]
    valid = [e for e in selected if e["id"] not in expired]
    if not valid:
        return QuestionDecision("Evidence expired", retrieved_ids, (), tuple(flags))

    disp = str(valid[0]["disposition"])
    mismatches = _condition_mismatches(question, valid) if disp in DRAFT_DISPOSITIONS else []
    if mismatches:
        disp = "Partial"
        flags.extend(mismatches)
    return QuestionDecision(disp, retrieved_ids, tuple(valid), tuple(flags))


def _draft_checked(question: str, cited: list[dict[str, Any]], drafter: Drafter, disposition: str) -> tuple[str, list[str], str]:
    raw_draft = drafter.draft(question, cited, disposition)
    draft_flags = check_draft(raw_draft, cited)
    if draft_flags:
        return StubDrafter().draft(question, cited, disposition), draft_flags, raw_draft
    return raw_draft, [], raw_draft


def _evidence_for(cited_ids: list[str], library: dict[str, dict[str, Any]], run_date: date) -> str:
    return "; ".join(
        str(library[cid]["evidence"])
        for cid in cited_ids
        if cid in library and not _is_expired(library[cid], run_date) and library[cid].get("evidence")
    )


def run_questionnaire(
    data_dir: Path = Path("data"),
    out_xlsx: Path = Path("examples/questionnaire_answered.xlsx"),
    out_log: Path = Path("examples/audit_log.jsonl"),
    drafter: Drafter | None = None,
    run_date: date = DEFAULT_RUN_DATE,
) -> list[dict[str, Any]]:
    drafter = drafter or StubDrafter()
    entries = yaml.safe_load((data_dir / "answer_library.yaml").read_text(encoding="utf-8"))["entries"]
    glossary_path = data_dir / "glossary.yaml"
    library = {e["id"]: e for e in entries}
    index = BM25Index(entries, load_glossary(glossary_path) if glossary_path.exists() else {})
    rows_in = list(openpyxl.load_workbook(data_dir / "questionnaire.xlsx")["Questionnaire"].iter_rows(min_row=2, values_only=True))

    wb_out = openpyxl.Workbook()
    ws = wb_out.active
    ws.title = "Questionnaire"
    ws.append(["No", "Bucket", "Question", "Language", "Disposition", "Draft answer", "Cited entries", "Evidence", "Flags", "Reviewer"])

    audit: list[dict[str, Any]] = []
    for q_no, bucket, question, lang in rows_in:
        decision = decide_question(str(question), index, library, run_date)
        candidates = list(decision.cited_entries)
        if decision.disposition in DRAFT_DISPOSITIONS:
            draft, draft_flags, model_draft = _draft_checked(str(question), candidates, drafter, decision.disposition)
            cited_ids = list(dict.fromkeys(c for c in _CITE_RE.findall(draft) if c in library))
        else:
            draft, draft_flags, model_draft = "", [], None
            cited_ids = [e["id"] for e in candidates]
        flags = list(decision.flags) + draft_flags
        evidence = _evidence_for(cited_ids, library, run_date)
        ws.append([q_no, bucket, question, lang, decision.disposition, draft, ", ".join(cited_ids), evidence, ", ".join(flags), ""])
        rec: dict[str, Any] = {
            "question_no": q_no, "disposition": decision.disposition, "retrieved_ids": list(decision.retrieved_ids),
            "cited_ids": cited_ids, "flags": flags, "drafter": drafter.name, "model": drafter.model,
            "prompt_sha256": drafter.prompt_sha256, "run_date": run_date.isoformat(),
        }
        if model_draft is not None:
            rec["model_draft"] = model_draft
            rec["draft_flagged"] = bool(draft_flags)
        audit.append(rec)

    out_xlsx.parent.mkdir(parents=True, exist_ok=True)
    wb_out.save(out_xlsx)
    out_log.parent.mkdir(parents=True, exist_ok=True)
    out_log.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in audit) + "\n", encoding="utf-8")
    return audit
