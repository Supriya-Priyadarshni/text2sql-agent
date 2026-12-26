"""Prompt builders and SQL extraction. Task tags let test doubles tell calls apart."""
from __future__ import annotations

import re

SQL_TAG = "[TASK:SQL]"
ANSWER_TAG = "[TASK:ANSWER]"

_SYSTEM = """{tag}
You are an expert {dialect} data analyst. Translate the user's question into ONE {dialect} query.

Database schema (table(column type [PK] [FK->table.column])):
{schema}
{hints}
Rules:
- Reply with only the SQL in a ```sql fenced block. No explanation.
- The query must be a single read-only SELECT (or WITH ... SELECT). Never modify data.
- Use only tables and columns that exist in the schema, spelled exactly as shown.
- {dialect_rules}
- Use JOINs along the foreign keys. Alias result columns clearly and ROUND money to 2 decimals.
- For "top N" / "most" / "best" questions use ORDER BY ... DESC LIMIT N.
"""


def build_system_prompt(schema_text: str, hints: list[str] | None = None, dialect: str = "SQLite") -> str:
    hint_block = ""
    if hints:
        hint_block = "\nDomain notes:\n" + "\n".join(f"- {h}" for h in hints) + "\n"
    return _SYSTEM.format(tag=SQL_TAG, schema=schema_text, hints=hint_block, dialect=dialect,
        dialect_rules=("SQLite dialect: dates via strftime(); '=' on text is case-sensitive." if dialect=="SQLite"
                       else "PostgreSQL dialect: use date_trunc, EXTRACT, standard casts and unqualified table names. Use only basic analytical built-ins; never call external, system or user-defined functions."))


def error_feedback(error: str, dialect: str = "SQLite") -> str:
    return (
        f"The query failed with this {dialect} error:\n{error}\n"
        "Fix the query. Re-check table and column names against the schema. "
        "Reply with only the corrected SQL in a ```sql block."
    )


def unsafe_feedback(reason: str) -> str:
    return (
        f"The safety gate rejected the query: {reason}. "
        "Reply with a single read-only SELECT statement in a ```sql block."
    )


def timeout_feedback(msg: str) -> str:
    return (
        f"The query was stopped: {msg}. Rewrite it to be cheaper (avoid cross joins, "
        "add the right join conditions, filter earlier). Reply with only the SQL in a ```sql block."
    )


def empty_feedback() -> str:
    return (
        "The query ran but returned 0 rows. Re-check the join conditions, filters and literal "
        "values (spelling, case, date format). If the question genuinely has no matching data, "
        "return the same query unchanged. Reply with only the SQL in a ```sql block."
    )


def null_feedback() -> str:
    return (
        "The query returned only NULL values, which usually means a wrong join, filter or "
        "aggregate. Re-check it. Reply with only the SQL in a ```sql block."
    )


def answer_messages(question: str, sql: str, columns: list[str], rows: list[tuple],
                    truncated: bool, total_rows: int) -> list[dict]:
    shown = rows[:25]
    table = " | ".join(columns) + "\n" + "\n".join(" | ".join("" if v is None else str(v) for v in r) for r in shown)
    note = ""
    if total_rows > len(shown):
        note = f"\n(Showing the first {len(shown)} of {total_rows}{'+' if truncated else ''} rows.)"
    system = (
        f"{ANSWER_TAG}\nYou explain database query results to a business user. Answer the question in "
        "1-3 plain sentences using ONLY the data shown. Quote the key numbers. Do not mention SQL, "
        "tables or columns. Do not invent anything that is not in the data."
    )
    user = f"Question: {question}\n\nResult:\n{table}{note}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


_FENCE = re.compile(r"```(?:sql|sqlite)?\s*\n?(.*?)```", re.S | re.I)
_BARE = re.compile(r"\b(with|select)\b.*", re.S | re.I)


def extract_sql(text: str) -> str:
    """Pull the SQL out of a model reply (fenced block, or bare statement)."""
    if not text:
        return ""
    m = _FENCE.search(text)
    if m:
        return m.group(1).strip()
    if "```" in text:  # unterminated fence
        return text.split("```", 1)[1].removeprefix("sql").removeprefix("SQL").strip()
    m = _BARE.search(text)
    return m.group(0).strip() if m else text.strip()
