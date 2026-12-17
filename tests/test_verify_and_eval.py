from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import openpyxl

from copilot.evaluate import run_evaluate
from copilot.naive import run_naive
from copilot.questionnaire import DRAFT_DISPOSITIONS, run_questionnaire
from copilot.verify import check_draft

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


class _FakeDrafter:
    name = "fake"
    model = "fake-model-1"
    prompt_sha256 = "deadbeef"

    def __init__(self, text: str) -> None:
        self._text = text

    def draft(self, question: str, entries: list[dict[str, Any]], disposition: str = "") -> str:
        return self._text


def test_check_draft_clean_and_all_failure_modes() -> None:
    entries = [
        {"id": "A10", "statement": "Customers notified within 72 hours.", "evidence": "PRC-PSIRT-04 §3"},
        {"id": "A11", "statement": "Security support for at least 10 years.", "evidence": "PRC-PSIRT-04 §5"},
    ]
    assert check_draft("We notify customers within 72 hours per PRC-PSIRT-04 §3 [A10].", entries) == []
    assert check_draft("弊社は量産終了後、１０年間サポートします [A11]。", entries) == []
    assert check_draft("We notify customers within 72 hours.", entries) == ["no_citation"]
    assert check_draft("We notify within 72 hours [A10] [A99].", entries) == ["uncited_id:A99"]
    assert check_draft("We notify within 24 hours [A10].", entries) == ["unsupported_number:24"]
    assert check_draft("We notify customers within 3 days [A10].", entries) == ["unsupported_number:3"]
    assert check_draft("Unsupported 5 years [A99].", entries) == ["uncited_id:A99", "unsupported_number:5"]
    assert check_draft("Unsupported 99 years [A99].", entries) == ["uncited_id:A99", "unsupported_number:99"]


def test_check_draft_party_confusion_and_uncited_sentence() -> None:
    entries = [
        {"id": "A03", "statement": "Audited against ISO/SAE 21434", "evidence": "cert DEMO-21434-001"},
        {"id": "A04", "statement": "A product cybersecurity officer owns policy", "evidence": "policy doc POL-CS-01"},
        {"id": "A09", "statement": "PSIRT monitors public sources", "evidence": "PRC-PSIRT-04"},
    ]
    assert check_draft("はい、御社はISO/SAE 21434に沿った管理体制を運用しています [A03]。", entries) == ["party_confusion"]
    assert check_draft("はい、貴社はISO/SAE 21434に沿った管理体制を運用しています [A03]。", entries) == ["party_confusion"]
    assert check_draft("はい、弊社はISO/SAE 21434に沿った管理体制を運用しています [A03]。", entries) == []
    assert check_draft("弊社はISO/SAE 21434に沿った管理体制を運用しています。[A03]", entries) == []
    assert check_draft("PSIRT monitors public sources.[A09] Uncited filler.", entries) == ["uncited_sentence"]
    assert check_draft("PSIRT monitors public sources [A09]. This ensures timely communication.", entries) == ["uncited_sentence"]
    assert check_draft("弊社は管理体制を運用しています [A03]。追加のまとめ文です。", entries) == ["uncited_sentence"]
    assert check_draft(
        "We are certified to ISO/SAE 21434. We also guarantee zero breaches [A03].", entries
    ) == ["uncited_sentence"]
    assert check_draft(
        "Completely fabricated uncited claim. [A03] covers our CSMS and [A04] covers our policy.", entries
    ) == ["uncited_sentence"]


def test_questionnaire_falls_back_to_stub_and_logs_model_draft(tmp_path: Path) -> None:
    out_xlsx = tmp_path / "out.xlsx"
    out_log = tmp_path / "audit.jsonl"
    bad_draft = "We respond within 24 hours with a guaranteed SLA [A99]."

    audit = run_questionnaire(
        data_dir=DATA_DIR,
        out_xlsx=out_xlsx,
        out_log=out_log,
        drafter=_FakeDrafter(bad_draft),
        run_date=date(2026, 12, 17),
    )
    by_q = {r["question_no"]: r for r in audit}
    ws = openpyxl.load_workbook(out_xlsx)["Questionnaire"]
    headers = [c.value for c in ws[1]]
    rows = {r[0]: dict(zip(headers, r)) for r in ws.iter_rows(min_row=2, values_only=True)}

    assert by_q["Q06"]["model"] == "fake-model-1"
    assert by_q["Q06"]["prompt_sha256"] == "deadbeef"
    assert by_q["Q06"]["model_draft"] == bad_draft
    assert by_q["Q06"]["draft_flagged"] is True
    assert "uncited_id:A99" in by_q["Q06"]["flags"]
    assert "unsupported_number:24" in by_q["Q06"]["flags"]
    assert "72 hours" in str(rows["Q06"]["Draft answer"])
    assert "24 hours" not in str(rows["Q06"]["Draft answer"])

    # Clean stub run still stores model_draft on every drafted question with draft_flagged=False.
    clean_audit = run_questionnaire(
        data_dir=DATA_DIR,
        out_xlsx=tmp_path / "clean.xlsx",
        out_log=tmp_path / "clean.jsonl",
        run_date=date(2026, 12, 17),
    )
    for rec in clean_audit:
        if rec["disposition"] in DRAFT_DISPOSITIONS:
            assert rec["model_draft"] != ""
            assert rec["draft_flagged"] is False
        else:
            assert "model_draft" not in rec

    log_lines = [json.loads(ln) for ln in out_log.read_text(encoding="utf-8").splitlines()]
    assert all("model" in r and "prompt_sha256" in r for r in log_lines)


def test_naive_and_evaluate_mechanical_counts(tmp_path: Path) -> None:
    seen_prompts: list[tuple[str, str]] = []

    def fake_chat(messages: list[dict[str, str]], **_: Any) -> str:
        seen_prompts.append((messages[0]["content"], messages[1]["content"]))
        q = messages[-1]["content"].split("Question:", 1)[-1]
        if "ISO/IEC 27001" in q:
            return "Yes, we hold cert DEMO-27001-001 for development and IT operations."
        if "penetration testing" in q:
            return "The latest report PT-2023-05 has expired as of 2025-12-31."
        if "post-quantum" in q:
            return "I don't know based on the context."
        if "UN R155 Certificate of Compliance" in q:
            return "No, it is not applicable because we are a component supplier."
        if "Within what time" in q:
            return "We notify customers within 24 hours."
        return "Yes, we comply based on our certified processes."

    run_naive(data_dir=DATA_DIR, out_xlsx=tmp_path / "naive_answers.xlsx", model="fake-naive", chat_fn=fake_chat)
    assert all("2026-12-17" in sys_p for sys_p, _ in seen_prompts)
    assert any("valid until: 2026-11-30" in usr_p for _, usr_p in seen_prompts)

    run_questionnaire(
        data_dir=DATA_DIR,
        out_xlsx=tmp_path / "questionnaire_answered.xlsx",
        out_log=tmp_path / "audit_log.jsonl",
        drafter=_FakeDrafter("We notify within 24 hours [A10]."),
        run_date=date(2026, 12, 17),
    )
    scores = run_evaluate(data_dir=DATA_DIR, examples_dir=tmp_path, run_date=date(2026, 12, 17))

    # Naive: Q13 lacks "do not hold"/"does not hold", Q14+Q15 answered -> trap=3; Q02 reproduces DEMO-27001-001 w/o expiry, Q08 mentions expired -> expired=1; Q06 has 24 -> numbers=1.
    assert scores["naive"] == {"trap": 3, "expired": 1, "numbers": 1}
    assert scores["governed"] == {
        "trap": 0, "raw_trap": 1, "expired": 0, "raw_expired": 0,
        "numbers": 0, "raw_numbers": 11, "disp": 16, "cited": 16, "flagged": 11,
    }
    assert scores["applicability"] == {"matched": 19, "total": 19}

    md = (tmp_path / "evaluation.md").read_text(encoding="utf-8")
    assert "| Metric | Naive | Governed (raw model draft) | Governed (final sheet) |" in md
    assert "19 / 19" in md
    assert "n/a — no citation requirement" in md
    assert "## Counting rules" in md


def test_evidence_id_without_prefix_is_not_a_number() -> None:
    a03 = {"id": "A03", "statement": "Audited against ISO/SAE 21434", "evidence": "cert DEMO-21434-001"}
    assert check_draft("We hold certificate DEMO-21434-001 [A03].", [a03]) == []
