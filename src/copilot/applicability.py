from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml


@dataclass(frozen=True)
class RegisterRow:
    id: str
    jurisdiction: str
    instrument: str
    clause: str
    mechanism: str
    obligation_holder: str
    supplier_effect: str
    scope_categories: tuple[str, ...]
    excluded_categories: tuple[str, ...]
    milestones: dict[str, date]
    verification: str
    source_url: str
    basis_quote: str
    regime: str
    role: str
    note: str = ""


@dataclass(frozen=True)
class Profile:
    id: str
    description: str
    jurisdiction: str
    category: str
    first_approval_date: date
    market_date: date
    has_ecu: bool
    connected: bool
    designed_to_pedal: bool
    aux_electric: bool
    use: str
    spare_part: bool


@dataclass(frozen=True)
class Verdict:
    regime: str
    result: str
    deciding_rows: tuple[str, ...]
    context_rows: tuple[str, ...] = ()
    from_date: date | None = None
    note: str = ""


def _split_cats(raw: str) -> tuple[str, ...]:
    return tuple(s.strip() for s in raw.split(";") if s.strip())


def load_register(path: Path) -> list[RegisterRow]:
    with path.open(encoding="utf-8", newline="") as f:
        return [
            RegisterRow(**{
                **r,
                "scope_categories": _split_cats(r["scope_categories"]),
                "excluded_categories": _split_cats(r["excluded_categories"]),
                "milestones": {k: date.fromisoformat(v) for k, v in json.loads(r["milestones"] or "{}").items()},
                "note": r.get("note", ""),
            })
            for r in csv.DictReader(f)
        ]


def load_profiles(path: Path) -> list[Profile]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    profiles: list[Profile] = []
    for p in data["profiles"]:
        first_approval = date.fromisoformat(str(p["first_approval_date"]))
        market = date.fromisoformat(str(p["market_date"])) if p.get("market_date") else first_approval
        profiles.append(Profile(
            id=str(p["id"]),
            description=str(p["description"]),
            jurisdiction=str(p["jurisdiction"]),
            category=str(p["category"]),
            first_approval_date=first_approval,
            market_date=market,
            has_ecu=bool(p["has_ecu"]),
            connected=bool(p["connected"]),
            designed_to_pedal=bool(p.get("designed_to_pedal", False)),
            aux_electric=bool(p.get("aux_electric", False)),
            use=str(p["use"]),
            spare_part=bool(p["spare_part"]),
        ))
    return profiles


def _match_pattern(profile: Profile, pattern: str) -> bool:
    # Support optional attribute predicates like EU:L1e[designed_to_pedal].
    if "[" in pattern and pattern.endswith("]"):
        cat, raw_attrs = pattern[:-1].split("[", 1)
        attrs = [a.strip() for a in raw_attrs.split(",") if a.strip()]
    else:
        cat, attrs = pattern, []
    if not (profile.category == cat or profile.category.startswith(f"{cat}-")):
        return False
    return all(bool(getattr(profile, attr, False)) for attr in attrs)


def _cat_match(profile: Profile, patterns: tuple[str, ...]) -> bool:
    return any(_match_pattern(profile, pat) for pat in patterns)


def _in_scope(profile: Profile, row: RegisterRow) -> bool:
    return _cat_match(profile, row.scope_categories) and not _cat_match(profile, row.excluded_categories)


def _eval_eu_r155(profile: Profile, by_id: dict[str, RegisterRow]) -> Verdict:
    r05, r06, r11 = by_id["R05"], by_id["R06"], by_id["R11"]
    if profile.spare_part:
        note = "obligations reach the original part only through the vehicle maker's supplier contract"
        return Verdict("UN R155 route", "does_not_apply", ("R01",), ("R02",), note=note)
    if _cat_match(profile, r11.excluded_categories):
        return Verdict("UN R155 route", "does_not_apply", ("R11",))
    if not _cat_match(profile, r11.scope_categories):
        return Verdict("UN R155 route", "needs_expert_review", ("R11",))
    if _cat_match(profile, r05.excluded_categories):
        return Verdict("UN R155 route", "does_not_apply", ("R05",), ("R11",))
    if not profile.has_ecu:
        return Verdict("UN R155 route", "does_not_apply", ("R01",), ("R05",))

    new_ms = r05.milestones["new_vehicle_type"]
    is_new = profile.first_approval_date >= new_ms
    ms_row = r05 if is_new else r06
    from_date = new_ms if is_new else r06.milestones["existing_vehicle_type"]
    deciding = ("R01", "R02", ms_row.id, "R11") if profile.use != "road" else ("R01", "R02", ms_row.id)
    context = ("R03", "R04") if profile.use != "road" else ("R03", "R04", "R11")
    return Verdict("UN R155 route", "applies", deciding, context, from_date)


def _eval_eu_cra(profile: Profile, by_id: dict[str, RegisterRow], register: list[RegisterRow]) -> Verdict:
    r07, r09, r11 = by_id["R07"], by_id["R09"], by_id["R11"]
    if profile.spare_part:
        return Verdict("CRA", "does_not_apply", ("R10",), ("R07",))
    if _in_scope(profile, r07) and _in_scope(profile, r11):
        return Verdict("CRA", "does_not_apply", ("R07",), ("R11",))
    if not profile.has_ecu:
        return Verdict("CRA", "does_not_apply", ("R08",), ("R11",))

    ms = r09.milestones["general_application"]
    note = f"Art 14 reporting starts {r09.milestones['art14_reporting'].isoformat()}"
    if profile.market_date < ms:
        note = f"market_date before {ms.isoformat()}; {note}"
    if _cat_match(profile, r07.excluded_categories):
        return Verdict("CRA", "applies", ("R07", "R08", "R09"), (), ms, note)
    assigned = tuple(r.id for r in register if r.role == "cra_assignment" and _in_scope(profile, r))
    if assigned:
        return Verdict("CRA", "applies", ("R08", "R09", *assigned), ("R11",), ms, note)
    return Verdict("CRA", "needs_expert_review", ("R08", "R11"), ("R07",))


def _eval_jp(profile: Profile, rows: list[RegisterRow]) -> Verdict:
    scope_rows = [r for r in rows if r.role == "scope"]
    context = tuple(r.id for r in rows if r.role == "context")
    matched = [r for r in scope_rows if _in_scope(profile, r)]
    if matched and profile.has_ecu:
        row = matched[0]
        if "new_vehicle_type" in row.milestones and "existing_vehicle_type" in row.milestones:
            new_ms = row.milestones["new_vehicle_type"]
            from_date = new_ms if profile.first_approval_date >= new_ms else row.milestones["existing_vehicle_type"]
            return Verdict(row.regime, "applies", (row.id,), context, from_date)
        return Verdict(row.regime, "needs_expert_review", (row.id,), note=f"requirement exists ({row.clause}); application dates not verified")
    return Verdict(scope_rows[0].regime, "needs_expert_review", tuple(r.id for r in scope_rows))


def _eval_monitor(profile: Profile, rows: list[RegisterRow]) -> list[Verdict]:
    return [
        Verdict(row.regime, "needs_expert_review" if _in_scope(profile, row) else "monitor", (row.id,))
        for row in rows
    ]


def evaluate_profile(profile: Profile, register: list[RegisterRow]) -> list[Verdict]:
    by_id = {r.id: r for r in register}
    if profile.jurisdiction == "EU":
        return [_eval_eu_r155(profile, by_id), _eval_eu_cra(profile, by_id, register)]
    jur_rows = [r for r in register if r.jurisdiction == profile.jurisdiction]
    if jur_rows and all(r.verification == "secondary" for r in jur_rows):
        return _eval_monitor(profile, jur_rows)
    if profile.jurisdiction == "JP":
        return [_eval_jp(profile, jur_rows)]
    return [Verdict(profile.jurisdiction, "needs_expert_review", tuple(r.id for r in jur_rows))]


def _reason(verdict: Verdict, by_id: dict[str, RegisterRow]) -> str:
    parts = [f"{r.id} ({r.instrument} {r.clause}: {r.mechanism})" for rid in verdict.deciding_rows if (r := by_id.get(rid))]
    text = "; ".join(parts)
    return f"{text}; {verdict.note}" if verdict.note else text


def render_report(items: list[tuple[str, Verdict]], by_id: dict[str, RegisterRow]) -> str:
    header = ["# Applicability Report", "", "| Profile | Regime | Result | From | Deciding rows | Reason |", "|---|---|---|---|---|---|"]
    body = [
        f"| {pid} | {v.regime} | {v.result} | {v.from_date.isoformat() if v.from_date else ''} | {', '.join(v.deciding_rows)} | {_reason(v, by_id)} |"
        for pid, v in items
    ]
    return "\n".join(header + body) + "\n"


def run_applicability(
    data_dir: Path = Path("data"),
    out_path: Path = Path("examples/applicability_report.md"),
) -> list[tuple[str, Verdict]]:
    register = load_register(data_dir / "register.csv")
    profiles = load_profiles(data_dir / "profiles.yaml")
    by_id = {r.id: r for r in register}
    items = [(p.id, v) for p in profiles for v in evaluate_profile(p, register)]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_report(items, by_id), encoding="utf-8")
    return items
