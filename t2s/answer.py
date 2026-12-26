"""Plain-English answer synthesis."""
from __future__ import annotations

from . import prompts
from .executor import QueryResult
from .llm import LLM, LLMError


def fallback_answer(result: QueryResult) -> str:
    """Deterministic answer used when the LLM cannot be reached for the summary."""
    if result.n_rows == 1 and len(result.columns) == 1:
        return f"{result.columns[0]}: {result.rows[0][0]}"
    more = "+" if result.truncated else ""
    if result.rows:
        preview = "; ".join(f"{c}: {str(v)[:100]}" for c,v in zip(result.columns[:6],result.rows[0][:6]))
        return f"The query returned {result.n_rows}{more} row(s). First result: {preview}."
    return "The query returned no rows."


def summarize(llm: LLM, question: str, sql: str, result: QueryResult) -> str:
    msgs = prompts.answer_messages(question, sql, result.columns, result.rows, result.truncated, result.n_rows)
    try:
        text = llm.chat(msgs).strip()
    except LLMError:
        raise
    return text or fallback_answer(result)
