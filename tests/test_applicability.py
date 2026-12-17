from __future__ import annotations

import csv
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from copilot.applicability import (
    evaluate_profile,
    load_profiles,
    load_register,
    run_applicability,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "data"


def _load_golden() -> list[dict[str, str]]:
    with (DATA_DIR / "golden_profiles.csv").open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


GOLDEN_ROWS = _load_golden()


@pytest.mark.parametrize(
    "golden",
    GOLDEN_ROWS,
    ids=[f"{r['profile_id']}-{r['regime']}" for r in GOLDEN_ROWS],
)
def test_golden_profile_verdicts(golden: dict[str, str]) -> None:
    register = load_register(DATA_DIR / "register.csv")
    profiles = {p.id: p for p in load_profiles(DATA_DIR / "profiles.yaml")}

    verdicts = {v.regime: v for v in evaluate_profile(profiles[golden["profile_id"]], register)}
    assert golden["regime"] in verdicts
    verdict = verdicts[golden["regime"]]

    assert verdict.result == golden["expected_result"]
    expected_rows = {r.strip() for r in golden["expected_rows"].split(";") if r.strip()}
    assert set(verdict.deciding_rows) == expected_rows
    expected_from = date.fromisoformat(golden["expected_from"]) if golden["expected_from"] else None
    assert verdict.from_date == expected_from


def test_l1e_b_moped_not_designed_to_pedal_gets_r155_not_cra() -> None:
    register = load_register(DATA_DIR / "register.csv")
    profiles = {p.id: p for p in load_profiles(DATA_DIR / "profiles.yaml")}

    moped = replace(profiles["P11"], designed_to_pedal=False, aux_electric=False)
    verdicts = {v.regime: v for v in evaluate_profile(moped, register)}
    assert verdicts["UN R155 route"].result == "applies"
    assert verdicts["UN R155 route"].from_date == date(2027, 12, 11)
    assert set(verdicts["UN R155 route"].deciding_rows) == {"R01", "R02", "R05"}
    assert verdicts["CRA"].result == "does_not_apply"
    assert set(verdicts["CRA"].deciding_rows) == {"R07"}


def test_cra_uses_has_ecu_not_connected_and_checks_market_date() -> None:
    register = load_register(DATA_DIR / "register.csv")
    profiles = {p.id: p for p in load_profiles(DATA_DIR / "profiles.yaml")}

    offline_pedelec = replace(profiles["P11"], connected=False)
    cra = {v.regime: v for v in evaluate_profile(offline_pedelec, register)}["CRA"]
    assert cra.result == "applies"
    assert cra.from_date == date(2027, 12, 11)

    no_ecu = replace(profiles["P11"], has_ecu=False)
    cra_no_ecu = {v.regime: v for v in evaluate_profile(no_ecu, register)}["CRA"]
    assert cra_no_ecu.result == "does_not_apply"

    early_market = replace(profiles["P11"], market_date=date(2026, 10, 1))
    cra_early = {v.regime: v for v in evaluate_profile(early_market, register)}["CRA"]
    assert cra_early.result == "applies"
    assert "2027-12-11" in cra_early.note


def test_p07_spare_and_p09_jp_notes() -> None:
    register = load_register(DATA_DIR / "register.csv")
    profiles = {p.id: p for p in load_profiles(DATA_DIR / "profiles.yaml")}

    p07_r155 = {v.regime: v for v in evaluate_profile(profiles["P07"], register)}["UN R155 route"]
    assert "obligations reach the original part only through the vehicle maker's supplier contract" in p07_r155.note

    p09_jp = evaluate_profile(profiles["P09"], register)[0]
    assert "requirement exists (第65条の4); application dates not verified" in p09_jp.note


def test_secondary_rows_never_yield_applies_or_does_not_apply() -> None:
    register = load_register(DATA_DIR / "register.csv")
    profiles = {p.id: p for p in load_profiles(DATA_DIR / "profiles.yaml")}

    for cat in ("IN:L", "IN:M"):
        prof = replace(profiles["P10"], category=cat)
        verdicts = evaluate_profile(prof, register)
        assert len(verdicts) == 1
        assert verdicts[0].result in {"monitor", "needs_expert_review"}
        assert "R14" in verdicts[0].deciding_rows


def test_cra_art14_note_on_p05_p06_and_p11() -> None:
    register = load_register(DATA_DIR / "register.csv")
    profiles = {p.id: p for p in load_profiles(DATA_DIR / "profiles.yaml")}

    for pid in ("P05", "P06", "P11"):
        verdicts = {v.regime: v for v in evaluate_profile(profiles[pid], register)}
        cra = verdicts["CRA"]
        assert cra.from_date == date(2027, 12, 11)
        assert "2026-09-11" in cra.note


def test_run_applicability_writes_per_regime_report(tmp_path: Path) -> None:
    out = tmp_path / "applicability_report.md"
    items = run_applicability(data_dir=DATA_DIR, out_path=out)

    assert len(items) == 19
    assert out.exists() and out.stat().st_size > 0
    content = out.read_text(encoding="utf-8")
    assert "| P01 | UN R155 route | applies | 2027-12-11 | R01, R02, R05 |" in content
    assert "| P02 | UN R155 route | applies | 2029-06-11 | R01, R02, R06 |" in content
    assert "| P11 | CRA | applies | 2027-12-11 | R07, R08, R09 |" in content
