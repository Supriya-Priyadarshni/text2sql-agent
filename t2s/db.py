"""Read-only connections and schema introspection."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

_ALLOWED_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    getattr(sqlite3, "SQLITE_RECURSIVE", 33),
}


def _authorizer(action, arg1, arg2, dbname, source):
    """SQLite-level safety net: only SELECT / column reads / functions are allowed."""
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


def connect_readonly(path: str | Path, guarded: bool = True) -> sqlite3.Connection:
    """Open the database read-only (``mode=ro``).

    With ``guarded=True`` an authorizer additionally denies everything except
    SELECT, so even a query that slips past the text-level gate cannot write
    (or run PRAGMA / ATTACH). Introspection uses ``guarded=False`` because it
    needs PRAGMA; that connection is still read-only.
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Database not found: {p}")
    conn = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, check_same_thread=False)
    if guarded:
        conn.set_authorizer(_authorizer)
    return conn


@dataclass
class Column:
    name: str
    type: str
    notnull: bool
    pk: bool
    fk: tuple[str, str] | None = None  # (ref_table, ref_column)


@dataclass
class Table:
    name: str
    columns: list[Column]
    row_count: int | None = None


@dataclass
class Schema:
    tables: list[Table] = field(default_factory=list)

    def table_names(self) -> set[str]:
        return {t.name for t in self.tables}

    def column_names(self, table: str) -> set[str]:
        for t in self.tables:
            if t.name == table:
                return {c.name for c in t.columns}
        return set()

    def to_prompt(self, with_counts: bool = True) -> str:
        """Compact one-line-per-table description for the LLM context."""
        lines = []
        for t in self.tables:
            cols = []
            for c in t.columns:
                bits = [c.name, c.type or "ANY"]
                if c.pk:
                    bits.append("PK")
                if c.fk:
                    bits.append(f"FK->{c.fk[0]}.{c.fk[1]}")
                if c.notnull and not c.pk:
                    bits.append("NOT NULL")
                cols.append(" ".join(bits))
            suffix = f"  -- {t.row_count} rows" if with_counts and t.row_count is not None else ""
            lines.append(f"{t.name}({', '.join(cols)}){suffix}")
        return "\n".join(lines)


def introspect(path: str | Path, with_counts: bool = True) -> Schema:
    """Read tables, columns, types, primary keys and foreign keys."""
    conn = connect_readonly(path, guarded=False)
    try:
        names = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table','view') "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        pk_of: dict[str, str] = {}
        infos: dict[str, list[tuple]] = {}
        for n in names:
            infos[n] = conn.execute(f'PRAGMA table_info("{n}")').fetchall()
            pks = [r[1] for r in infos[n] if r[5]]
            if len(pks) == 1:
                pk_of[n] = pks[0]
        tables = []
        for n in names:
            fks: dict[str, tuple[str, str]] = {}
            for r in conn.execute(f'PRAGMA foreign_key_list("{n}")').fetchall():
                ref_table, from_col, to_col = r[2], r[3], r[4]
                fks[from_col] = (ref_table, to_col or pk_of.get(ref_table, "?"))
            cols = [
                Column(name=r[1], type=(r[2] or "").upper(), notnull=bool(r[3]), pk=bool(r[5]), fk=fks.get(r[1]))
                for r in infos[n]
            ]
            count = None
            if with_counts:
                try:
                    count = conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0]
                except sqlite3.Error:
                    count = None
            tables.append(Table(n, cols, count))
        return Schema(tables)
    finally:
        conn.close()
