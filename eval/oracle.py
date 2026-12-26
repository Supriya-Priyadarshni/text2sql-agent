"""A fake 'model' that answers with the gold SQL, optionally breaking the first attempt.

Used only to validate the eval harness and the self-correction accounting
without a real model. Its numbers say nothing about any LLM's quality.
"""
from __future__ import annotations

from t2s.prompts import ANSWER_TAG

FAULTS = ("error", "empty", "silent")


class OracleLLM:
    def __init__(self, gold_by_question: dict[str, str], break_first: dict[str, str] | None = None):
        self.gold = gold_by_question
        self.break_first = break_first or {}

    def chat(self, messages: list[dict]) -> str:
        if ANSWER_TAG in messages[0]["content"]:
            return "Oracle answer (harness validation only)."
        question = messages[1]["content"]
        attempt = sum(1 for m in messages if m["role"] == "assistant")
        gold = self.gold[question].rstrip(";")
        fault = self.break_first.get(question)
        if attempt == 0 and fault:
            if fault == "error":
                gold = gold.replace("SELECT ", "SELECT bogus_col, ", 1)
            elif fault == "empty":
                gold = f"SELECT * FROM ({gold}) WHERE 1 = 0"
            elif fault == "silent":
                gold = f"SELECT * FROM ({gold}) LIMIT 1"
        return f"```sql\n{gold}\n```"
