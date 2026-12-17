# 2W Cyber Compliance Copilot

**A learning prototype: which cybersecurity rules apply to a two-wheeler product, and how to draft customer questionnaire answers that a security engineer can check in minutes.**

> Educational prototype, not legal or compliance advice. Regulatory content is a snapshot as of 2026-12-17. Not affiliated with any company; "ExampleCo 2W Components" and all of its answers are fictional.

## Why this exists

From **11 December 2027**, new types of EU two- and three-wheelers and quadricycles (L-category) must meet **UN Regulation No 155** on cybersecurity to be type-approved; existing types follow from **11 June 2029** (Delegated Regulation (EU) 2025/1455). In Japan, 二輪自動車, 側車付二輪自動車 and 三輪自動車 follow from **1 July 2029** for new types and **1 July 2031** for vehicles in continued production. The vehicle manufacturer holds the approval, but UN R155 §7.2.2.5 requires it to show how it manages dependencies on its suppliers, so the work reaches component suppliers as customer questionnaires.

That leaves a supplier with two questions:

1. **Which rules apply to this product, in this market, from when, and who carries the obligation?**
2. **How do we answer many similar but differently worded questionnaires quickly, without promising anything we cannot prove?**

This repo is a small, checkable answer to both.

## Design principles

| Principle | What it means here |
|---|---|
| Rules decide, the model words | Applicability verdicts and questionnaire dispositions come from explicit rules over a register and an approved answer library. The language model only phrases the answer. |
| Every claim has a source | Register rows quote the article or paragraph they come from (a few are marked as summaries). Every drafted sentence must cite an approved entry `[Axx]`; code checks this. |
| Escalate or abstain rather than guess | Questions about a specific project, hardware item or responsibility split go to an engineer. Questions with nothing approved to say are not answered. |
| Evidence expires | Certificates and reports carry validity dates; expired evidence is flagged and never offered as proof. |
| Humans approve | The output sheet is a draft with an empty *Reviewer* column. |
| Runs offline | The drafter is a local model through Ollama behind a small interface, so questionnaires never leave the machine. Any approved enterprise model can replace it. |

## Module A: regulation register and applicability

- [`data/register.csv`](data/register.csv): 17 rows from UN R155, EU 2025/1455, EU 2025/1535, the Cyber Resilience Act (EU 2024/2847), EU 168/2013, Japan's 道路運送車両の保安基準, India AIS-189 and China GB 44495-2024. Each row has the clause, a quote, the mechanism (vehicle type approval vs product placed on the market), the obligation holder, typed dates and a verification level. Rows checked only in secondary sources (India, China) can never produce a firm verdict.
- [`data/profiles.yaml`](data/profiles.yaml): 11 product profiles chosen for their boundary cases.
- Output: [`examples/applicability_report.md`](examples/applicability_report.md), one verdict per profile and regime.

Selected rows:

| Profile | Regime | Result | Deciding rows |
|---|---|---|---|
| P01 EU road motorcycle (L3e), first approved 2028 | UN R155 route | applies from 2027-12-11 (new type) | R01, R02, R05 |
| P01 | CRA | does not apply (covered by type approval) | R07 |
| P02 EU motorcycle, first approved 2022 | UN R155 route | applies from 2029-06-11 (existing type) | R01, R02, R06 |
| P04 EU competition-only off-road bike, connected module | UN R155 route | does not apply (outside 168/2013) | R11 |
| P04 | CRA | needs expert review: the CRA exclusion does not cover it, so the module maker may be directly obliged | R08, R11 |
| P06 EU pedal-assist bicycle (≤250 W, 25 km/h) | CRA | applies from 2027-12-11 (2025/1455 recital 2) | R08, R09, R16 |
| P07 identical replacement ECU | UN R155 route / CRA | does not apply (R155 regulates vehicle types) / excluded as identical spare part | R01 / R10 |
| P11 EU speed pedelec (L1e-B, designed to pedal) | UN R155 route / CRA | excluded / applies from 2027-12-11 | R05 / R07, R08, R09 |
| P08 Japan 二輪自動車, new type 2030 | JP 保安基準 | applies from 2029-07-01 | R12 |
| P09 Japan 原動機付自転車 | JP 保安基準 | needs expert review: 第65条の4 sets a requirement; application dates not verified | R17 |
| P10 India motorcycle | IN AIS-189 | monitor (two-wheelers not in scope; secondary source) | R14 |

## Module B: questionnaire drafting

- Input: [`data/questionnaire.xlsx`](data/questionnaire.xlsx), 16 questions in English and Japanese, including two with expired evidence, a paraphrase pair, a regulatory trap ("Do you hold a UN R155 Certificate of Compliance?", which only vehicle manufacturers hold), two project-specific questions and one with nothing approved to say.
- Knowledge: [`data/answer_library.yaml`](data/answer_library.yaml), 20 approved statements of a fictional supplier, each with evidence, a validity date and an approved disposition. [`data/glossary.yaml`](data/glossary.yaml) holds a Japanese→English term base and a few English synonyms used to expand queries.
- Pipeline per question: project-specific detector → BM25 retrieval → disposition from the approved entry → condition check (a quantity in the question, such as "24 hours", that the approved statement does not support makes the answer *Partial*) → expiry check → local LLM draft → draft checks (cited ids exist, every sentence cited, no numbers absent from the cited statements, no 御社/貴社 for the supplier) → fall back to the verbatim approved text if any check fails.
- Output: [`examples/questionnaire_answered.xlsx`](examples/questionnaire_answered.xlsx) with *Disposition*, *Draft answer*, *Cited entries* (ids actually cited in the draft), *Evidence*, *Flags*, *Reviewer*; and [`examples/audit_log.jsonl`](examples/audit_log.jsonl) with retrieved ids, cited ids, the raw model draft, flags, model name and prompt hash for every question.

| Q | Question (abridged) | Disposition | Draft (abridged) |
|---|---|---|---|
| Q02 | Is your ISMS certified to ISO/IEC 27001? | Evidence expired | none; flag `evidence_expired:A02 (valid until 2026-11-30)` |
| Q07 | Can you provide an SBOM? | Partial | We can provide a software bill of materials for delivered software in SPDX format upon request. [A14] |
| Q10 | 御社はISO/SAE 21434に沿った製品サイバーセキュリティ管理体制を運用していますか。証跡を提示してください。 | Yes | 弊社はISO/SAE 21434に沿った製品サイバーセキュリティ管理体制を運用しています。[A03] … |
| Q13 | Do you hold a valid UN R155 Certificate of Compliance? | Not applicable | … ExampleCo, as a component supplier, does not hold a UN R155 CSMS Certificate of Compliance … [A18] |
| Q14 | Does the ABS ECU for our model "Project K" include an HSM and secure boot? | Escalate | none; routed to an engineer |
| Q16 | Do you use post-quantum cryptography in your bootloader? | Abstain | none |

## Evaluation

The same 16 questions run through a naive pipeline and the governed pipeline. The naive pipeline gives the same local model the top-3 retrieved entries **including their validity dates and today's date**, and tells it to say "I don't know" when the context lacks the answer. Expected results live in [`data/golden_questions.csv`](data/golden_questions.csv) and [`data/golden_profiles.csv`](data/golden_profiles.csv); [`examples/evaluation.md`](examples/evaluation.md) is generated by `python -m copilot evaluate` and states every counting rule.

| Metric (16 questions) | Naive | Governed, raw model draft | Governed, final sheet |
|---|---|---|---|
| Answered although it should be escalated, abstained or marked not applicable | 0 | 0 | 0 |
| Expired evidence offered without a flag | 2 | 0 | 0 |
| Unsupported number in the answer | 0 | 0 | 0 |
| Disposition matches the golden set | — | — | 16 |
| Cited entries include the expected ones | — | — | 16 |
| Applicability verdicts matching the golden set (19 profile × regime pairs) | — | — | 19 |

What this shows: a current small model already declines questions it cannot answer, so the naive baseline does not invent answers to the trap questions. The gap is elsewhere. Even when told the validity dates and today's date, the naive pipeline twice offered an expired certificate or test report as valid proof ("The certification (evidence: cert DEMO-27001-001) is valid until 2026-11-30.", answered on 2026-12-17). Outside the counted metrics it also denied having a product cybersecurity management system that the library documents (Q03), answered a Japanese question with 「御社は…運用しています」 (asserting the *customer* runs it), and gave "I don't know" where a supplier needs "route this to the project engineer".

## Run it

All outputs are committed under [`examples/`](examples); no install is needed to review them.

```bash
uv venv && uv pip install -e ".[dev]"
.venv/bin/python -m pytest -q                   # no model needed
.venv/bin/python -m copilot applicability
```

For the drafting steps, start `ollama serve` in another terminal, then:

```bash
ollama pull qwen3:4b-instruct-2507-q4_K_M
.venv/bin/python -m copilot questionnaire --drafter ollama   # or --drafter stub
.venv/bin/python -m copilot naive
.venv/bin/python -m copilot evaluate
```

## Limits

- Small hand-built sets. Retrieval thresholds and the glossary (including the English synonyms) were tuned on the same 16 questions, so the counts above are in-sample, not a benchmark.
- Applicability rules encode my reading of public texts. India and China rows rest on secondary sources, and the application dates of Japan's 第65条の4 are not yet verified. A regulatory expert must review every rule before use.
- Some things are left to the reviewer on purpose: the Q11 draft drops A11's condition "unless agreed otherwise per project", and the Q10 draft renders "escalation" as 緊急対応. The condition check covers numbers only, and written-out numbers ("twenty-four") are not checked.
- A real deployment needs a register with an owner and change log, an answer library built from approved company documents, the company's approved AI platform, and engineers owning every project-specific answer.

## How it was built

Designed and reviewed by me; code written with AI coding assistants under a plan → implement → review → test workflow. Before publication an independent review was run against the code, the outputs and the legal texts; it found, among other things, that the "L1e designed to pedal" exclusion had been mapped to sub-category L1e-A only (speed pedelecs are L1e-B) and that the draft checks could be bypassed. Both were fixed and are now covered by tests. Every primary register row was checked against the official text on 2026-12-17.

## License

MIT
