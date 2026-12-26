"""Text-level safety gate: a single read-only SELECT, nothing else.

This is the first of three layers (the others are the read-only connection and
the SQLite authorizer in db.py, plus timeout and row cap in executor.py).
"""
from __future__ import annotations

import re


class UnsafeSQLError(ValueError):
    """The generated SQL was rejected by the safety gate."""


# Strings/identifiers/comments in one pass so '--' inside a string is not a comment.
_TOKEN = re.compile(r"('(?:[^']|'')*')|(\"(?:[^\"]|\"\")*\")|(--[^\n]*)|(/\*.*?\*/)", re.S)
_LITERAL = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"", re.S)
_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|vacuum|reindex|"
    r"truncate|begin|commit|rollback|savepoint|release|load_extension|readfile|writefile)\b"
    r"|\breplace\s+into\b",
    re.I,
)


def strip_comments(sql: str) -> str:
    def repl(m: re.Match) -> str:
        return " " if (m.group(3) or m.group(4)) else m.group(0)

    return _TOKEN.sub(repl, sql)


def validate_select_only(sql: str) -> str:
    """Return the cleaned statement or raise :class:`UnsafeSQLError`."""
    if not sql or not sql.strip():
        raise UnsafeSQLError("empty query")
    cleaned = strip_comments(sql).strip()
    while cleaned.endswith(";"):
        cleaned = cleaned[:-1].rstrip()
    if not cleaned:
        raise UnsafeSQLError("empty query")
    scan = _LITERAL.sub("''", cleaned)  # keywords inside strings/identifiers are fine
    if ";" in scan:
        raise UnsafeSQLError("multiple statements are not allowed")
    first = re.match(r"\s*(\w+)", scan)
    if not first or first.group(1).lower() not in ("select", "with"):
        raise UnsafeSQLError("only SELECT queries are allowed")
    bad = _FORBIDDEN.search(scan)
    if bad:
        raise UnsafeSQLError(f"forbidden keyword: {bad.group(0).upper()}")
    return cleaned
