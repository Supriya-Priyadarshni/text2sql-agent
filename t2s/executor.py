"""Run a validated query with a timeout and a row cap."""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass

from .safety import UnsafeSQLError, validate_select_only

__all__ = ["QueryResult", "QueryError", "QueryTimeout", "UnsafeSQLError", "run_query"]


class QueryError(Exception):
    """The database rejected or failed the query."""


class QueryTimeout(QueryError):
    """The query ran longer than the allowed time."""


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    truncated: bool = False
    elapsed_s: float = 0.0

    @property
    def n_rows(self) -> int:
        return len(self.rows)


def _clean(value):
    if isinstance(value, (bytes, bytearray)):
        return f"<blob {len(value)} bytes>"
    return value


def run_query(conn: sqlite3.Connection, sql: str, row_cap: int = 500, timeout_s: float = 5.0) -> QueryResult:
    safe_sql = validate_select_only(sql)  # raises UnsafeSQLError
    start = time.monotonic()
    deadline = start + timeout_s
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
    try:
        cur = conn.execute(safe_sql)
        fetched = cur.fetchmany(row_cap + 1)
        columns = [d[0] for d in (cur.description or [])]
        cur.close()
    except sqlite3.OperationalError as e:
        if "interrupted" in str(e).lower():
            raise QueryTimeout(f"query exceeded the {timeout_s:g}s time limit") from e
        raise QueryError(str(e)) from e
    except sqlite3.Error as e:
        raise QueryError(str(e)) from e
    finally:
        conn.set_progress_handler(None, 0)
    truncated = len(fetched) > row_cap
    rows = [tuple(_clean(v) for v in r) for r in fetched[:row_cap]]
    return QueryResult(columns, rows, truncated, time.monotonic() - start)
