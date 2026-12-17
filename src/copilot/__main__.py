from __future__ import annotations
import argparse, sys
from copilot.applicability import run_applicability
from copilot.evaluate import run_evaluate
from copilot.llm import OllamaDrafter, StubDrafter
from copilot.naive import run_naive
from copilot.questionnaire import run_questionnaire


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="copilot")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("applicability", help="Run applicability rules and write report")
    q_sub = sub.add_parser("questionnaire", help="Draft questionnaire answers and write outputs")
    q_sub.add_argument("--drafter", choices=["stub", "ollama"], default="stub")
    sub.add_parser("naive", help="Run naive baseline with Ollama and write outputs")
    sub.add_parser("evaluate", help="Compare naive vs governed outputs and write evaluation.md")
    args = parser.parse_args(argv)
    if args.command == "applicability":
        run_applicability()
    elif args.command == "questionnaire":
        run_questionnaire(drafter=OllamaDrafter() if args.drafter == "ollama" else StubDrafter())
    elif args.command == "naive":
        run_naive()
    elif args.command == "evaluate":
        run_evaluate()
    return 0


if __name__ == "__main__":
    sys.exit(main())
