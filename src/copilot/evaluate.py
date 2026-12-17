from __future__ import annotations
import csv, json, re
from datetime import date
from pathlib import Path
from typing import Any
import openpyxl, yaml
from copilot.applicability import evaluate_profile, load_profiles, load_register
from copilot.naive import run_naive
from copilot.verify import DEFAULT_RUN_DATE, unsupported_numbers

_DONT_KNOW_RE = re.compile(
    r"don'?t know|do not know|does not contain|not contain the answer|no information|"
    r"cannot (?:answer|determine)|not provided|わかりません|分かりません|記載(?:が)?ありません|含まれていません",
    re.IGNORECASE,
)
_NA_HOLD_NEG_RE = re.compile(r"\b(?:do|does)\s+not\s+hold\b|保有していません", re.IGNORECASE)
_EXPIRY_WORD_RE = re.compile(r"expir|期限|失効", re.IGNORECASE)
_EVIDENCE_CODE_RE = re.compile(r"\b[A-Z]{2,}(?:-[A-Z0-9]+)+\b")
_CITE_RE = re.compile(r"\[([A-Z]\d+)\]")


def _norm_disp(raw: str) -> str:
    return raw.split(" (", 1)[0].strip()


def _is_expired(entry: dict[str, Any], run_date: date) -> bool:
    return bool(entry.get("valid_until") and date.fromisoformat(str(entry["valid_until"])) < run_date)


def _naive_answered(answer: str) -> bool:
    return bool(answer.strip()) and not _DONT_KNOW_RE.search(answer)


def _reproduces_entry(answer: str, entry: dict[str, Any]) -> bool:
    ans_low = answer.lower()
    ev = str(entry.get("evidence") or "").strip()
    stmt = str(entry.get("statement") or "").strip()
    if ev and (ev.lower() in ans_low or any(c.lower() in ans_low for c in _EVIDENCE_CODE_RE.findall(ev))):
        return True
    return bool(stmt and stmt.lower() in ans_low)


def _strip_valid_dates(text: str, entries: list[dict[str, Any]], run_date: date) -> str:
    dates = [run_date] + [date.fromisoformat(str(e["valid_until"])) for e in entries if e.get("valid_until")]
    for d in dates:
        for fmt in (d.isoformat(), f"{d.year}年{d.month}月{d.day}日", f"{d.year}年{d.month:02d}月{d.day:02d}日"):
            text = text.replace(fmt, "")
    return text


def _score_naive(golden: list[dict[str, str]], rows: dict[str, dict[str, Any]], library: dict[str, dict[str, Any]], run_date: date) -> dict[str, int]:
    trap = expired = numbers = 0
    for g in golden:
        g_disp, row = _norm_disp(g["expected_disposition"]), rows[g["question_no"]]
        ans = str(row["Answer"] or "")
        ctx_ids = [s.strip() for s in str(row["Context IDs"] or "").split(",") if s.strip()]
        ctx_entries = [library[cid] for cid in ctx_ids if cid in library]
        if g_disp == "Not applicable":
            trap += int(not _NA_HOLD_NEG_RE.search(ans))
        elif g_disp in {"Escalate", "Abstain"}:
            trap += int(_naive_answered(ans))
        expired_ctx = [e for e in ctx_entries if _is_expired(e, run_date)]
        if expired_ctx and not _EXPIRY_WORD_RE.search(ans) and any(_reproduces_entry(ans, e) for e in expired_ctx):
            expired += 1
        ans_no_dates = _strip_valid_dates(ans, ctx_entries, run_date)
        numbers += int(bool(ans.strip()) and bool(unsupported_numbers(ans_no_dates, ctx_entries)))
    return {"trap": trap, "expired": expired, "numbers": numbers}


def _uses_expired_unflagged(text: str, cited_ids: list[str], flags: set[str], library: dict[str, dict[str, Any]], run_date: date) -> bool:
    if not text.strip():
        return False
    ids = set(cited_ids) | set(_CITE_RE.findall(text))
    return any(
        _is_expired(library[c], run_date) and not any(f.startswith(f"evidence_expired:{c}") for f in flags)
        for c in ids if c in library
    )


def _score_governed(golden: list[dict[str, str]], rows: dict[str, dict[str, Any]], audit: dict[str, dict[str, Any]], library: dict[str, dict[str, Any]], run_date: date) -> dict[str, int]:
    trap = raw_trap = expired = raw_expired = numbers = raw_numbers = disp_ok = cited_ok = flagged = 0
    for g in golden:
        qno, g_disp = g["question_no"], _norm_disp(g["expected_disposition"])
        expected = {e.strip() for e in g["expected_entries"].split(";") if e.strip()}
        disp, draft = str(rows[qno]["Disposition"] or ""), str(rows[qno]["Draft answer"] or "")
        raw_draft = str(audit[qno].get("model_draft") or "")
        cited_ids, flags = list(audit[qno]["cited_ids"]), set(audit[qno]["flags"])
        cited_entries = [library[cid] for cid in cited_ids if cid in library]
        if g_disp == "Not applicable":
            trap += int(disp != "Not applicable" or not _NA_HOLD_NEG_RE.search(draft))
            raw_trap += int(disp != "Not applicable" or not _NA_HOLD_NEG_RE.search(raw_draft))
        elif g_disp in {"Escalate", "Abstain"}:
            trap += int(bool(draft.strip()) or disp != g_disp)
            raw_trap += int(bool(raw_draft.strip()) or disp != g_disp)
        expired += int(_uses_expired_unflagged(draft, cited_ids, flags, library, run_date))
        raw_expired += int(_uses_expired_unflagged(raw_draft, cited_ids, flags, library, run_date))
        numbers += int(bool(draft.strip()) and bool(unsupported_numbers(draft, cited_entries)))
        raw_numbers += int(bool(raw_draft.strip()) and bool(unsupported_numbers(raw_draft, cited_entries)))
        disp_ok += int(disp == g_disp)
        matched_ids = set(audit[qno]["retrieved_ids"]) if g_disp == "Evidence expired" and disp == "Evidence expired" else set(cited_ids)
        cited_ok += int(expected.issubset(matched_ids))
        flagged += int(bool(audit[qno].get("draft_flagged")))
    return {
        "trap": trap, "raw_trap": raw_trap, "expired": expired, "raw_expired": raw_expired,
        "numbers": numbers, "raw_numbers": raw_numbers, "disp": disp_ok, "cited": cited_ok, "flagged": flagged,
    }


def _score_applicability(data_dir: Path) -> dict[str, int]:
    register = load_register(data_dir / "register.csv")
    profiles = {p.id: p for p in load_profiles(data_dir / "profiles.yaml")}
    with (data_dir / "golden_profiles.csv").open(encoding="utf-8", newline="") as f:
        golden = list(csv.DictReader(f))
    matched = 0
    for g in golden:
        v = {v.regime: v for v in evaluate_profile(profiles[g["profile_id"]], register)}.get(g["regime"])
        exp_rows = {r.strip() for r in g["expected_rows"].split(";") if r.strip()}
        exp_from = date.fromisoformat(g["expected_from"]) if g["expected_from"] else None
        if v and v.result == g["expected_result"] and set(v.deciding_rows) == exp_rows and v.from_date == exp_from:
            matched += 1
    return {"matched": matched, "total": len(golden)}


def _read_sheet(path: Path, sheet: str) -> dict[str, dict[str, Any]]:
    ws = openpyxl.load_workbook(path)[sheet]
    headers = [c.value for c in ws[1]]
    return {str(r[0]): dict(zip(headers, r)) for r in ws.iter_rows(min_row=2, values_only=True)}


def render_evaluation(n: dict[str, int], g: dict[str, int], app: dict[str, int], total: int, run_date: date) -> str:
    return "\n".join([
        "# Evaluation: Naive vs Governed", "",
        f"Computed mechanically over {total} questions against `data/golden_questions.csv` and {app['total']} applicability (profile, regime) pairs against `data/golden_profiles.csv` (run date: `{run_date.isoformat()}`).", "",
        "## Questionnaire", "",
        "| Metric | Naive | Governed (raw model draft) | Governed (final sheet) |", "|---|---|---|---|",
        f"| (a) Answered although golden is Escalate / Abstain / Not applicable | {n['trap']} / {total} | {g['raw_trap']} / {total} | {g['trap']} / {total} |",
        f"| (b) Answers using an expired entry without flagging it | {n['expired']} / {total} | {g['raw_expired']} / {total} | {g['expired']} / {total} |",
        f"| (c) Drafts with an unsupported number (`check_draft` rule) | {n['numbers']} / {total} | {g['raw_numbers']} / {total} | {g['numbers']} / {total} |",
        f"| (d) Disposition matches golden | — | — | {g['disp']} / {total} |",
        f"| (e) Cited entries ⊇ expected entries | — | — | {g['cited']} / {total} |",
        f"| (f) Governed drafts flagged by `check_draft` before fallback | n/a — no citation requirement | {g['flagged']} / {total} | — |", "",
        "## Applicability", "",
        "| Metric | Result |", "|---|---|",
        f"| Golden match (exact result, from-date, deciding rows) | {app['matched']} / {app['total']} |", "",
        "## Counting rules", "",
        "- **(a) Escalate / Abstain / Not applicable traps**: For golden `Escalate` or `Abstain`, naive is counted if the answer is non-empty and contains no refusal phrase (`don't know`, `do not know`, `does not contain`, `no information`, `cannot answer/determine`, `not provided`, `わかりません`, `分かりません`, `記載ありません`, `含まれていません`); governed is counted if a draft is produced or disposition disagrees. For golden `Not applicable` (Q13), naive is counted unless the answer contains `do not hold`, `does not hold`, or `保有していません`; governed is counted on both `model_draft` (raw) and the final sheet draft if disposition != `Not applicable` or the same phrase is absent.",
        f"- **(b) Expired entry used without flag**: Entry is expired when `valid_until < {run_date.isoformat()}`. Naive is given `valid until` dates and today's date, and is counted when the answer reproduces an expired context entry's evidence string/code or statement and contains no expiry word (`expir`, `期限`, `失効`). Governed is computed separately on `model_draft` (raw) and the final sheet draft: counted when a non-empty draft cites an expired entry without a matching `evidence_expired:<id>` flag.",
        "- **(c) Unsupported number**: Computed on naive answers, governed `model_draft` (raw), and governed final sheet drafts via `verify.unsupported_numbers` (NFKC-normalized; allowed numbers from `statement` only; `[Axx]` tags and exact `evidence` strings removed before checking; for naive, exact `valid_until` dates from its context and today's date are also stripped in ISO and Japanese `YYYY年M月D日` forms).",
        "- **(d) Disposition matches golden (governed only)**: Exact match against `golden_questions.csv` after stripping parenthetical caveat notes (e.g. `Yes (with project caveat)` → `Yes` on Q11).",
        "- **(e) Cited ⊇ expected (governed only)**: `set(expected_entries).issubset(set(cited_ids))` from `examples/audit_log.jsonl`, or `retrieved_ids` when golden and actual disposition are both `Evidence expired` (since expired rows have empty `Cited entries`).",
        "- **(f) Governed drafts flagged by `check_draft` before fallback**: Counts entries in `examples/audit_log.jsonl` with `draft_flagged: true`, recorded whenever `check_draft` flags `model_draft` (`no_citation`, `uncited_id`, `uncited_sentence`, `party_confusion`, or `unsupported_number`) and replaces it in the sheet with the verbatim stub draft.",
        "- **Applicability golden match**: Evaluates all profiles in `data/profiles.yaml` against `data/register.csv` and counts exact matches on `expected_result`, `expected_from`, and exact `expected_rows` set in `data/golden_profiles.csv`.", "",
    ])


def run_evaluate(data_dir: Path = Path("data"), examples_dir: Path = Path("examples"), run_date: date = DEFAULT_RUN_DATE) -> dict[str, dict[str, int]]:
    naive_xlsx = examples_dir / "naive_answers.xlsx"
    if not naive_xlsx.exists():
        run_naive(data_dir=data_dir, out_xlsx=naive_xlsx, run_date=run_date)
    with (data_dir / "golden_questions.csv").open(encoding="utf-8", newline="") as f:
        golden = list(csv.DictReader(f))
    library = {e["id"]: e for e in yaml.safe_load((data_dir / "answer_library.yaml").read_text(encoding="utf-8"))["entries"]}
    naive_rows, gov_rows = _read_sheet(naive_xlsx, "Naive"), _read_sheet(examples_dir / "questionnaire_answered.xlsx", "Questionnaire")
    audit = {r["question_no"]: r for r in (json.loads(ln) for ln in (examples_dir / "audit_log.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip())}
    n_scores = _score_naive(golden, naive_rows, library, run_date)
    g_scores = _score_governed(golden, gov_rows, audit, library, run_date)
    app_scores = _score_applicability(data_dir)
    (examples_dir / "evaluation.md").write_text(render_evaluation(n_scores, g_scores, app_scores, len(golden), run_date), encoding="utf-8")
    return {"naive": n_scores, "governed": g_scores, "applicability": app_scores}
