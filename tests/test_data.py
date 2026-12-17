from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

import openpyxl
import yaml

DATA_DIR = Path(__file__).resolve().parents[1] / "data"

VALID_PROFILE_RESULTS = {
    "applies",
    "does_not_apply",
    "needs_expert_review",
    "monitor",
}
VALID_REGIMES = {"UN R155 route", "CRA", "JP 保安基準", "IN AIS-189", "CN GB 44495"}
VALID_ROLES = {"scope", "exclusion", "milestone", "context", "cra_assignment"}
VALID_ENTRY_DISPOSITIONS = {"Yes", "Partial", "Not applicable", "Escalate"}


def _read_csv(name: str) -> list[dict[str, str]]:
    with (DATA_DIR / name).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_row_counts_and_unique_ids() -> None:
    register = _read_csv("register.csv")
    profiles = yaml.safe_load((DATA_DIR / "profiles.yaml").read_text(encoding="utf-8"))["profiles"]
    library = yaml.safe_load((DATA_DIR / "answer_library.yaml").read_text(encoding="utf-8"))["entries"]
    glossary = yaml.safe_load((DATA_DIR / "glossary.yaml").read_text(encoding="utf-8"))
    golden_profiles = _read_csv("golden_profiles.csv")
    golden_questions = _read_csv("golden_questions.csv")

    wb = openpyxl.load_workbook(DATA_DIR / "questionnaire.xlsx")
    assert "Questionnaire" in wb.sheetnames
    ws = wb["Questionnaire"]
    q_rows = list(ws.iter_rows(min_row=2, values_only=True))

    assert len(register) == 17
    assert len(profiles) == 11
    assert len(library) == 20
    assert len(glossary["ja_to_en"]) >= 12
    assert len(q_rows) == 16
    assert len(golden_profiles) == 19
    assert len(golden_questions) == 16

    assert len({r["id"] for r in register}) == 17
    assert len({p["id"] for p in profiles}) == 11
    assert len({e["id"] for e in library}) == 20
    assert len({r[0] for r in q_rows}) == 16
    assert len({(r["profile_id"], r["regime"]) for r in golden_profiles}) == 19
    assert len({r["profile_id"] for r in golden_profiles}) == 11
    assert len({r["question_no"] for r in golden_questions}) == 16


def test_golden_references_exist() -> None:
    register = _read_csv("register.csv")
    register_ids = {r["id"] for r in register}
    for row in register:
        assert row["regime"] in VALID_REGIMES
        assert row["role"] in VALID_ROLES

    profile_ids = {
        p["id"]
        for p in yaml.safe_load((DATA_DIR / "profiles.yaml").read_text(encoding="utf-8"))["profiles"]
    }
    library = yaml.safe_load((DATA_DIR / "answer_library.yaml").read_text(encoding="utf-8"))["entries"]
    library_ids = {e["id"] for e in library}
    for entry in library:
        assert entry["disposition"] in VALID_ENTRY_DISPOSITIONS

    wb = openpyxl.load_workbook(DATA_DIR / "questionnaire.xlsx")
    q_ids = {r[0] for r in wb["Questionnaire"].iter_rows(min_row=2, values_only=True)}

    for row in _read_csv("golden_profiles.csv"):
        assert row["profile_id"] in profile_ids
        assert row["regime"] in VALID_REGIMES
        assert row["expected_result"] in VALID_PROFILE_RESULTS
        if row["expected_from"]:
            date.fromisoformat(row["expected_from"])
        for ref in row["expected_rows"].split(";"):
            if ref.strip():
                assert ref.strip() in register_ids

    for row in _read_csv("golden_questions.csv"):
        assert row["question_no"] in q_ids
        for ref in row["expected_entries"].split(";"):
            if ref.strip():
                assert ref.strip() in library_ids


def test_dates_parse_and_japanese_preserved() -> None:
    for row in _read_csv("register.csv"):
        assert row["verification"] in {"primary", "secondary"}
        milestones = json.loads(row["milestones"] or "{}")
        for val in milestones.values():
            date.fromisoformat(val)

    profiles = yaml.safe_load((DATA_DIR / "profiles.yaml").read_text(encoding="utf-8"))["profiles"]
    for prof in profiles:
        date.fromisoformat(str(prof["first_approval_date"]))
        if prof.get("market_date"):
            date.fromisoformat(str(prof["market_date"]))

    library = yaml.safe_load((DATA_DIR / "answer_library.yaml").read_text(encoding="utf-8"))["entries"]
    for entry in library:
        if entry["valid_until"] is not None:
            date.fromisoformat(str(entry["valid_until"]))

    wb = openpyxl.load_workbook(DATA_DIR / "questionnaire.xlsx")
    q_map = {r[0]: r[2] for r in wb["Questionnaire"].iter_rows(min_row=2, values_only=True)}
    assert q_map["Q10"] == "御社はISO/SAE 21434に沿った製品サイバーセキュリティ管理体制を運用していますか。証跡を提示してください。"
    assert q_map["Q11"] == "量産終了後、何年間脆弱性対応を継続しますか。"
