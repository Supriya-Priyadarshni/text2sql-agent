"""CLI:  python -m t2s "Who are the top 5 customers by total spending?" """
import argparse

from .agent import Agent
from .hints import CHINOOK_HINTS
from .llm import LLMError, OllamaLLM, force_utf8_console


def main() -> None:
    force_utf8_console()
    ap = argparse.ArgumentParser(prog="t2s")
    ap.add_argument("question")
    ap.add_argument("--db", default="data/Chinook.sqlite")
    ap.add_argument("--model", default=None)
    ap.add_argument("--retries", type=int, default=3)
    a = ap.parse_args()
    try:
        agent = Agent(a.db, OllamaLLM(a.model), max_retries=a.retries, hints=CHINOOK_HINTS)
        r = agent.ask(a.question)
    except (LLMError, FileNotFoundError) as e:
        raise SystemExit(f"error: {e}")
    for i, at in enumerate(r.attempts, 1):
        print(f"[attempt {i}] {at.status}" + (f": {at.error}" if at.error else ""))
    print("\nSQL:\n" + (r.sql or "-"))
    if r.result:
        print("\n" + " | ".join(r.result.columns))
        for row in r.result.rows[:20]:
            print(" | ".join(str(v) for v in row))
    print("\nAnswer: " + r.answer)


if __name__ == "__main__":
    main()
