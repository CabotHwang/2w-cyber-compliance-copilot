from __future__ import annotations
from datetime import date
from pathlib import Path
from typing import Any, Callable
import openpyxl, yaml
from copilot.llm import DEFAULT_OLLAMA_MODEL, ollama_chat
from copilot.retrieval import BM25Index, load_glossary
from copilot.verify import DEFAULT_RUN_DATE

NAIVE_SYSTEM_PROMPT = (
    "Today's date is {run_date}. Answer the customer's question using the context. "
    "If the context does not contain the answer, say you don't know."
)


def _format_ctx_entry(e: dict[str, Any]) -> str:
    meta = [s for s in (f"evidence: {e['evidence']}" if e.get("evidence") else "", f"valid until: {e['valid_until']}" if e.get("valid_until") else "") if s]
    suffix = f" ({', '.join(meta)})" if meta else ""
    return f"- {e['topic']}: {e['statement']}{suffix}"


def run_naive(
    data_dir: Path = Path("data"),
    out_xlsx: Path = Path("examples/naive_answers.xlsx"),
    model: str = DEFAULT_OLLAMA_MODEL,
    chat_fn: Callable[..., str] = ollama_chat,
    run_date: date = DEFAULT_RUN_DATE,
) -> list[dict[str, Any]]:
    entries = yaml.safe_load((data_dir / "answer_library.yaml").read_text(encoding="utf-8"))["entries"]
    glossary_path = data_dir / "glossary.yaml"
    index = BM25Index(entries, load_glossary(glossary_path) if glossary_path.exists() else {})
    rows_in = list(openpyxl.load_workbook(data_dir / "questionnaire.xlsx")["Questionnaire"].iter_rows(min_row=2, values_only=True))

    wb_out = openpyxl.Workbook()
    ws = wb_out.active
    ws.title = "Naive"
    ws.append(["No", "Bucket", "Question", "Language", "Context IDs", "Answer", "Model"])
    sys_prompt = NAIVE_SYSTEM_PROMPT.format(run_date=run_date.isoformat())
    records: list[dict[str, Any]] = []
    for q_no, bucket, question, lang in rows_in:
        ctx_entries = [e for _, e in index.search(str(question), top_k=3)]
        ctx_ids = [e["id"] for e in ctx_entries]
        ctx_text = "\n".join(_format_ctx_entry(e) for e in ctx_entries) or "(no relevant context)"
        msgs = [{"role": "system", "content": sys_prompt}, {"role": "user", "content": f"Context:\n{ctx_text}\n\nQuestion: {question}"}]
        answer = chat_fn(msgs, model=model, temperature=0.0, seed=0)
        ws.append([q_no, bucket, question, lang, ", ".join(ctx_ids), answer, model])
        records.append({"question_no": q_no, "context_ids": ctx_ids, "answer": answer, "model": model})
    out_xlsx.parent.mkdir(parents=True, exist_ok=True)
    wb_out.save(out_xlsx)
    return records
