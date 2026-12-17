from __future__ import annotations
import hashlib, json, urllib.request
from typing import Any, Protocol

DEFAULT_OLLAMA_MODEL = "qwen3:4b-instruct-2507-q4_K_M"
DEFAULT_OLLAMA_URL = "http://localhost:11434/api/chat"
GOVERNED_SYSTEM_PROMPT = (
    "Answer the customer's question as the supplier in first person ('we' / 弊社; never use 御社 or 貴社 for the supplier) "
    "using ONLY the provided approved statements in the question's language. "
    "Use every provided statement, writing one sentence per statement and ending each sentence with its [Axx] citation before the period; "
    "keep all conditions and caveats (such as 'unless agreed otherwise per project'); "
    "add no closing or summary sentence, no extra claims, and no numbered lists. "
    "If Disposition is Partial, state the condition (e.g. on request) without starting with Yes. "
    "If Disposition is Not applicable, state that it does not apply and why."
)


def ollama_chat(messages: list[dict[str, str]], model: str = DEFAULT_OLLAMA_MODEL, temperature: float = 0.0, seed: int = 0, url: str = DEFAULT_OLLAMA_URL, timeout: int = 120) -> str:
    payload = {"model": model, "messages": messages, "stream": False, "options": {"temperature": temperature, "seed": seed}}
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return str(json.loads(resp.read().decode("utf-8"))["message"]["content"]).strip()


class Drafter(Protocol):
    name: str
    model: str
    prompt_sha256: str
    def draft(self, question: str, entries: list[dict[str, Any]], disposition: str = "") -> str: ...


class StubDrafter:
    name = "stub"
    model = "stub"
    prompt_sha256 = ""
    def draft(self, question: str, entries: list[dict[str, Any]], disposition: str = "") -> str:
        return ". ".join(f"{e['statement']} [{e['id']}]" for e in entries) + ("." if entries else "")


class OllamaDrafter:
    name = "ollama"
    def __init__(self, model: str = DEFAULT_OLLAMA_MODEL, temperature: float = 0.0, seed: int = 0, url: str = DEFAULT_OLLAMA_URL) -> None:
        self.model, self.temperature, self.seed, self.url = model, temperature, seed, url
        self.prompt_sha256 = hashlib.sha256(GOVERNED_SYSTEM_PROMPT.encode("utf-8")).hexdigest()

    def draft(self, question: str, entries: list[dict[str, Any]], disposition: str = "") -> str:
        lines = [f"[{e['id']}] {e['statement']}" + (f" (evidence: {e['evidence']})" if e.get("evidence") else "") for e in entries]
        disp_line = f"Disposition: {disposition}\n" if disposition else ""
        user_msg = f"{disp_line}Question: {question}\n\nApproved statements:\n" + "\n".join(lines)
        return ollama_chat([{"role": "system", "content": GOVERNED_SYSTEM_PROMPT}, {"role": "user", "content": user_msg}], self.model, self.temperature, self.seed, self.url)
