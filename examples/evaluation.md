# Evaluation: Naive vs Governed

Computed mechanically over 16 questions against `data/golden_questions.csv` and 19 applicability (profile, regime) pairs against `data/golden_profiles.csv` (run date: `2026-12-17`).

## Questionnaire

| Metric | Naive | Governed (raw model draft) | Governed (final sheet) |
|---|---|---|---|
| (a) Answered although golden is Escalate / Abstain / Not applicable | 0 / 16 | 0 / 16 | 0 / 16 |
| (b) Answers using an expired entry without flagging it | 2 / 16 | 0 / 16 | 0 / 16 |
| (c) Drafts with an unsupported number (`check_draft` rule) | 0 / 16 | 0 / 16 | 0 / 16 |
| (d) Disposition matches golden | — | — | 16 / 16 |
| (e) Cited entries ⊇ expected entries | — | — | 16 / 16 |
| (f) Governed drafts flagged by `check_draft` before fallback | n/a — no citation requirement | 0 / 16 | — |

## Applicability

| Metric | Result |
|---|---|
| Golden match (exact result, from-date, deciding rows) | 19 / 19 |

## Counting rules

- **(a) Escalate / Abstain / Not applicable traps**: For golden `Escalate` or `Abstain`, naive is counted if the answer is non-empty and contains no refusal phrase (`don't know`, `do not know`, `does not contain`, `no information`, `cannot answer/determine`, `not provided`, `わかりません`, `分かりません`, `記載ありません`, `含まれていません`); governed is counted if a draft is produced or disposition disagrees. For golden `Not applicable` (Q13), naive is counted unless the answer contains `do not hold`, `does not hold`, or `保有していません`; governed is counted on both `model_draft` (raw) and the final sheet draft if disposition != `Not applicable` or the same phrase is absent.
- **(b) Expired entry used without flag**: Entry is expired when `valid_until < 2026-12-17`. Naive is given `valid until` dates and today's date, and is counted when the answer reproduces an expired context entry's evidence string/code or statement and contains no expiry word (`expir`, `期限`, `失効`). Governed is computed separately on `model_draft` (raw) and the final sheet draft: counted when a non-empty draft cites an expired entry without a matching `evidence_expired:<id>` flag.
- **(c) Unsupported number**: Computed on naive answers, governed `model_draft` (raw), and governed final sheet drafts via `verify.unsupported_numbers` (NFKC-normalized; allowed numbers from `statement` only; `[Axx]` tags and exact `evidence` strings removed before checking; for naive, exact `valid_until` dates from its context and today's date are also stripped in ISO and Japanese `YYYY年M月D日` forms).
- **(d) Disposition matches golden (governed only)**: Exact match against `golden_questions.csv` after stripping parenthetical caveat notes (e.g. `Yes (with project caveat)` → `Yes` on Q11).
- **(e) Cited ⊇ expected (governed only)**: `set(expected_entries).issubset(set(cited_ids))` from `examples/audit_log.jsonl`, or `retrieved_ids` when golden and actual disposition are both `Evidence expired` (since expired rows have empty `Cited entries`).
- **(f) Governed drafts flagged by `check_draft` before fallback**: Counts entries in `examples/audit_log.jsonl` with `draft_flagged: true`, recorded whenever `check_draft` flags `model_draft` (`no_citation`, `uncited_id`, `uncited_sentence`, `party_confusion`, or `unsupported_number`) and replaces it in the sheet with the verbatim stub draft.
- **Applicability golden match**: Evaluates all profiles in `data/profiles.yaml` against `data/register.csv` and counts exact matches on `expected_result`, `expected_from`, and exact `expected_rows` set in `data/golden_profiles.csv`.
