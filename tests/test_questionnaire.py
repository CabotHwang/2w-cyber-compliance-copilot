from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path
from typing import Any

import openpyxl
import yaml

from copilot.llm import StubDrafter
from copilot.questionnaire import DRAFT_DISPOSITIONS, decide_question, run_questionnaire
from copilot.retrieval import BM25Index, load_glossary, tokenize
from copilot.verify import verify_citations

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def _normalize_golden_disposition(raw: str) -> str:
    # Strip non-mechanical caveat notes (e.g. "Yes (with project caveat)" -> "Yes").
    return raw.split(" (", 1)[0].strip()


def _load_index() -> tuple[BM25Index, dict[str, dict[str, Any]]]:
    entries = yaml.safe_load((DATA_DIR / "answer_library.yaml").read_text(encoding="utf-8"))["entries"]
    glossary = load_glossary(DATA_DIR / "glossary.yaml")
    return BM25Index(entries, glossary), {e["id"]: e for e in entries}


def test_questionnaire_matches_golden_16_of_16(tmp_path: Path) -> None:
    out_xlsx = tmp_path / "questionnaire_answered.xlsx"
    out_log = tmp_path / "audit_log.jsonl"

    audit = run_questionnaire(
        data_dir=DATA_DIR,
        out_xlsx=out_xlsx,
        out_log=out_log,
        run_date=date(2026, 12, 17),
    )

    assert out_xlsx.exists() and out_xlsx.stat().st_size > 0
    assert out_log.exists() and out_log.stat().st_size > 0
    assert len(audit) == 16

    wb = openpyxl.load_workbook(out_xlsx)
    ws = wb["Questionnaire"]
    headers = [cell.value for cell in ws[1]]
    assert headers == [
        "No", "Bucket", "Question", "Language", "Disposition",
        "Draft answer", "Cited entries", "Evidence", "Flags", "Reviewer",
    ]
    rows = {r[0]: dict(zip(headers, r)) for r in ws.iter_rows(min_row=2, values_only=True)}
    by_q = {rec["question_no"]: rec for rec in audit}

    with (DATA_DIR / "golden_questions.csv").open(encoding="utf-8", newline="") as f:
        golden = list(csv.DictReader(f))

    for g in golden:
        qno = g["question_no"]
        expected_disp = _normalize_golden_disposition(g["expected_disposition"])
        expected_entries = {e.strip() for e in g["expected_entries"].split(";") if e.strip()}
        actual_disp = rows[qno]["Disposition"]
        actual_cited = set(by_q[qno]["cited_ids"])

        assert actual_disp == expected_disp, f"{qno}: got {actual_disp}, expected {expected_disp}"
        if actual_disp == "Evidence expired":
            assert actual_cited == set()
            assert (rows[qno]["Cited entries"] or "") == ""
            assert (rows[qno]["Evidence"] or "") == ""
            assert expected_entries.issubset(set(by_q[qno]["retrieved_ids"]))
        else:
            assert expected_entries.issubset(actual_cited), f"{qno}: {actual_cited} missing {expected_entries}"
        assert rows[qno]["Reviewer"] in (None, "")
        draft = rows[qno]["Draft answer"] or ""
        if actual_disp in DRAFT_DISPOSITIONS:
            assert draft != "", f"{qno}: expected draft for {actual_disp}"
        else:
            assert draft == "", f"{qno}: unexpected draft for {actual_disp}"

    log_lines = [json.loads(line) for line in out_log.read_text(encoding="utf-8").splitlines()]
    assert len(log_lines) == 16
    assert "evidence_expired:A02 (valid until 2026-11-30)" in by_q["Q02"]["flags"]
    assert "evidence_expired:A08 (valid until 2025-12-31)" in by_q["Q08"]["flags"]
    # Escalated questions still log real BM25 retrieved_ids.
    assert "A05" in by_q["Q15"]["retrieved_ids"]
    assert by_q["Q15"]["cited_ids"] == ["A19"]


def test_cited_entries_and_evidence_reflect_final_draft(tmp_path: Path) -> None:
    class _SingleCiteDrafter:
        name = "single"
        model = "single"
        prompt_sha256 = ""

        def draft(self, question: str, entries: list[dict[str, Any]], disposition: str = "") -> str:
            first = entries[0]
            return f"{first['statement']} [{first['id']}]."

    out_xlsx = tmp_path / "out.xlsx"
    audit = run_questionnaire(data_dir=DATA_DIR, out_xlsx=out_xlsx, out_log=tmp_path / "log.jsonl", drafter=_SingleCiteDrafter())
    by_q = {r["question_no"]: r for r in audit}
    ws = openpyxl.load_workbook(out_xlsx)["Questionnaire"]
    headers = [c.value for c in ws[1]]
    rows = {r[0]: dict(zip(headers, r)) for r in ws.iter_rows(min_row=2, values_only=True)}

    # Q03 retrieves A03 and A04, but the draft cites only A03.
    assert by_q["Q03"]["cited_ids"] == ["A03"]
    assert rows["Q03"]["Cited entries"] == "A03"
    assert rows["Q03"]["Evidence"] == "cert DEMO-21434-001"


def test_project_detector_precision_and_japanese() -> None:
    index, library = _load_index()

    audit_q = decide_question(
        "For our supplier audit, is your ISMS certified to ISO/IEC 27001?",
        index,
        library,
        run_date=date(2026, 12, 17),
    )
    assert audit_q.disposition == "Evidence expired"
    assert audit_q.cited_entries == ()
    assert "evidence_expired:A02 (valid until 2026-11-30)" in audit_q.flags

    ja_proj = decide_question(
        "当社の「プロジェクトK」向けECUでTARAを実施するのは貴社ですか当社ですか。",
        index,
        library,
        run_date=date(2026, 12, 17),
    )
    assert ja_proj.disposition == "Escalate"
    assert [e["id"] for e in ja_proj.cited_entries] == ["A19"]
    assert len(ja_proj.retrieved_ids) > 0

    ja_hw = decide_question("ECUにセキュアブートは搭載されていますか。", index, library, run_date=date(2026, 12, 17))
    assert ja_hw.disposition == "Escalate"
    assert [e["id"] for e in ja_hw.cited_entries] == ["A20"]


def test_condition_mismatch_downgrades_to_partial_and_flags() -> None:
    index, library = _load_index()

    q_24h = decide_question(
        "Can you notify us within 24 hours after confirming a vulnerability in a delivered product?",
        index,
        library,
        run_date=date(2026, 12, 17),
    )
    assert q_24h.disposition == "Partial"
    assert "condition_mismatch:24 hours" in q_24h.flags
    draft_24h = StubDrafter().draft("", list(q_24h.cited_entries), q_24h.disposition)
    assert "72 hours" in draft_24h and "[A10]" in draft_24h

    q_15y = decide_question(
        "Do you provide security support for 15 years after end of production?",
        index,
        library,
        run_date=date(2026, 12, 17),
    )
    assert q_15y.disposition == "Partial"
    assert "condition_mismatch:15 years" in q_15y.flags
    draft_15y = StubDrafter().draft("", list(q_15y.cited_entries), q_15y.disposition)
    assert "10 years" in draft_15y and "[A11]" in draft_15y

    q_72h = decide_question(
        "Can you notify us within 72 hours after confirming a vulnerability in a delivered product?",
        index,
        library,
        run_date=date(2026, 12, 17),
    )
    assert q_72h.disposition == "Yes"
    assert not any(f.startswith("condition_mismatch:") for f in q_72h.flags)


def test_tokenizer_splits_on_hyphens() -> None:
    assert tokenize("sub-suppliers post-production") == ["sub", "supplier", "post", "production"]


def test_partial_expiry_drops_expired_entry_and_flags() -> None:
    entries = yaml.safe_load((DATA_DIR / "answer_library.yaml").read_text(encoding="utf-8"))["entries"]
    patched = [
        {**e, "valid_until": "2025-12-31"} if e["id"] == "A10" else e
        for e in entries
    ]
    library = {e["id"]: e for e in patched}
    index = BM25Index(patched, load_glossary(DATA_DIR / "glossary.yaml"))

    decision = decide_question(
        "Describe your post-production vulnerability handling process.",
        index,
        library,
        run_date=date(2026, 12, 17),
    )

    assert decision.disposition == "Yes"
    assert [e["id"] for e in decision.cited_entries] == ["A09"]
    assert decision.flags == ("evidence_expired:A10 (valid until 2025-12-31)",)


def test_bucket_column_does_not_affect_routing(tmp_path: Path) -> None:
    for name in ("answer_library.yaml", "glossary.yaml"):
        (tmp_path / name).write_text((DATA_DIR / name).read_text(encoding="utf-8"), encoding="utf-8")
    wb = openpyxl.load_workbook(DATA_DIR / "questionnaire.xlsx")
    ws = wb["Questionnaire"]
    for row in ws.iter_rows(min_row=2):
        row[1].value = "SCRAMBLED_BUCKET"
    wb.save(tmp_path / "questionnaire.xlsx")

    orig = run_questionnaire(data_dir=DATA_DIR, out_xlsx=tmp_path / "a.xlsx", out_log=tmp_path / "a.jsonl")
    scrambled = run_questionnaire(data_dir=tmp_path, out_xlsx=tmp_path / "b.xlsx", out_log=tmp_path / "b.jsonl")

    assert [(r["question_no"], r["disposition"], r["cited_ids"]) for r in orig] == [
        (r["question_no"], r["disposition"], r["cited_ids"]) for r in scrambled
    ]


def test_verify_citations_expired() -> None:
    lib = {
        "A01": {"id": "A01", "valid_until": "2027-09-30"},
        "A02": {"id": "A02", "valid_until": "2026-11-30"},
    }
    flags = verify_citations(["A01", "A02", "A99"], lib, run_date=date(2026, 12, 17))
    assert flags == ["evidence_expired:A02"]
