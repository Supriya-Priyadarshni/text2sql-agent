"""SQLite and restricted PostgreSQL query backends.

PostgreSQL is admin-configured, not a browser-provided network destination.
Only trusted schemas containing ordinary tables should be granted to the reader.
"""
from __future__ import annotations

import time
import uuid
from datetime import date, datetime, time as dt_time
from decimal import Decimal
from pathlib import Path
from typing import Protocol

import psycopg
from psycopg import sql as pgsql
from sqlglot import exp, parse
from sqlglot.optimizer.scope import traverse_scope

from .db import Column, Schema, Table, connect_readonly, introspect
from .executor import QueryError, QueryResult, QueryTimeout, run_query
from .safety import UnsafeSQLError, validate_select_only

class Backend(Protocol):
    dialect: str
    schema: Schema
    conn: object
    def run(self, statement: str, row_cap: int, timeout_s: float) -> QueryResult: ...
    def close(self) -> None: ...

class SQLiteBackend:
    dialect = "SQLite"

    def __init__(self, path: str | Path, schema: Schema | None = None):
        self.schema = schema or introspect(path)
        self.conn = connect_readonly(path)
    def run(self, statement, row_cap, timeout_s):
        return run_query(self.conn, statement, row_cap, timeout_s)
    def close(self):
        self.conn.close()

# Conservative subset of built-in analytical functions and SQL syntax represented as functions
# by the parser. Unknown / qualified functions, table-valued functions and external extensions
# are rejected instead of trusting transaction read-only mode to prevent side effects.
_SAFE_FUNCTIONS = {
    "ABS", "AVG", "COUNT", "SUM", "MIN", "MAX", "ROUND", "CEIL", "CEILING", "FLOOR",
    "COALESCE", "NULLIF", "LOWER", "UPPER", "LENGTH", "CHAR_LENGTH", "TRIM", "LTRIM", "RTRIM",
    "SUBSTRING", "CONCAT", "CONCAT_WS", "REPLACE", "CAST", "TRY_CAST", "EXTRACT", "DATE_TRUNC",
    "TIMESTAMP_TRUNC", "DATE", "CURRENT_DATE", "CURRENT_TIMESTAMP", "TO_CHAR", "TO_DATE",
    "ROW_NUMBER", "RANK", "DENSE_RANK", "LAG", "LEAD", "FIRST_VALUE", "LAST_VALUE", "NTILE",
    "STDDEV", "STDDEV_POP", "STDDEV_SAMP", "VARIANCE", "VAR_POP", "VAR_SAMP",
    "GREATEST", "LEAST", "CASE", "IF", "AND", "OR", "NOT", "MOD", "POWER", "SQRT",
    "POSITION", "STR_POSITION", "DATE_PART", "STRING_AGG", "GROUP_CONCAT",
}

def validate_postgres(statement: str, schema_name: str, tables: set[str]) -> str:
    cleaned = validate_select_only(statement)
    try:
        statements = parse(cleaned, read="postgres")
        if len(statements) != 1 or not isinstance(statements[0], (exp.Select, exp.SetOperation)):
            raise UnsafeSQLError("Expected exactly one SELECT query.")
        root = statements[0]
        if any(isinstance(n, (exp.DML, exp.DDL, exp.Into, exp.Lock, exp.Command)) for n in root.walk()):
            raise UnsafeSQLError("Writes, SELECT INTO, locking and commands are not allowed.")
        for node in root.find_all(exp.Func):
            name = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).upper()
            if name not in _SAFE_FUNCTIONS or isinstance(node.parent, exp.Dot):
                raise UnsafeSQLError(f"Function {name} is outside the approved analytical subset.")
        # Scope resolution distinguishes CTE aliases/subqueries from physical tables.
        for scope in traverse_scope(root):
            for _, (_, source) in scope.selected_sources.items():
                if isinstance(source, exp.Table):
                    name = source.name if source.this.args.get("quoted") else source.name.lower()
                    db = source.db
                    db_ident = source.args.get("db")
                    if db and not db_ident.args.get("quoted"):
                        db = db.lower()
                    if (not isinstance(source.this, exp.Identifier) or source.catalog or
                        (db and db != schema_name) or name not in tables):
                        raise UnsafeSQLError("Only approved data tables are allowed.")
        # Explicit table-valued functions must never bypass scope resolution.
        if any(not isinstance(table.this, exp.Identifier) for table in root.find_all(exp.Table)):
            raise UnsafeSQLError("Table-valued functions are not allowed.")
        return cleaned
    except UnsafeSQLError:
        raise
    except Exception as exc:
        raise UnsafeSQLError("SQL could not be safely parsed as PostgreSQL.") from exc

def _value(v):
    if isinstance(v, Decimal):
        return float(v)  # display/chart compatibility; not intended for financial accounting
    if isinstance(v, (date, datetime, dt_time)):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray, memoryview)):
        return f"<blob {len(v)} bytes>"
    if isinstance(v, (str, int, float, bool, type(None))):
        return v
    return str(v)

class PostgresBackend:
    dialect = "PostgreSQL"

    def __init__(self, dsn: str, schema_name: str = "analytics"):
        self.schema_name = schema_name
        self.conn = psycopg.connect(dsn, autocommit=True, connect_timeout=5)
        try:
            # Reject obviously elevated or schema-owning accounts. Least-privilege grants
            # are also required from the actual database administrator.
            flags = self.conn.execute("""
                SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication,
                       has_schema_privilege(current_user, %s, 'CREATE')
                FROM pg_roles WHERE rolname=current_user
            """, (schema_name,)).fetchone()
            if not flags or any(flags):
                raise QueryError("Use a dedicated non-admin reader with no schema CREATE privilege.")
            self.schema = self._introspect()
            if not self.schema.tables:
                raise QueryError("No readable tables in the configured schema.")
        except Exception:
            self.conn.close()
            raise

    def _introspect(self):
        schema = self.schema_name
        with self.conn.transaction():
            self.conn.execute("SET TRANSACTION READ ONLY")
            self.conn.execute("SET LOCAL statement_timeout = '5s'")
            rows = self.conn.execute("""
                SELECT c.table_name,c.column_name,c.data_type,c.is_nullable
                FROM information_schema.columns c
                JOIN information_schema.tables t
                  ON t.table_schema=c.table_schema AND t.table_name=c.table_name
                WHERE c.table_schema=%s AND t.table_type='BASE TABLE'
                  AND has_table_privilege(format('%%I.%%I',c.table_schema,c.table_name),'SELECT')
                ORDER BY c.table_name,c.ordinal_position
            """, (schema,)).fetchall()
            keys = self.conn.execute("""
                SELECT cls.relname, attr.attname
                FROM pg_constraint c
                JOIN pg_class cls ON cls.oid=c.conrelid
                JOIN pg_namespace ns ON ns.oid=cls.relnamespace
                JOIN pg_attribute attr ON attr.attrelid=cls.oid AND attr.attnum=ANY(c.conkey)
                WHERE ns.nspname=%s AND c.contype='p'
            """, (schema,)).fetchall()
            fks = self.conn.execute("""
                SELECT src.relname, sa.attname, dst.relname, da.attname
                FROM pg_constraint c
                JOIN pg_class src ON src.oid=c.conrelid
                JOIN pg_class dst ON dst.oid=c.confrelid
                JOIN pg_namespace sn ON sn.oid=src.relnamespace
                JOIN pg_namespace dn ON dn.oid=dst.relnamespace
                JOIN LATERAL unnest(c.conkey,c.confkey) AS k(s,d) ON true
                JOIN pg_attribute sa ON sa.attrelid=src.oid AND sa.attnum=k.s
                JOIN pg_attribute da ON da.attrelid=dst.oid AND da.attnum=k.d
                WHERE c.contype='f' AND sn.nspname=%s AND dn.nspname=%s
            """, (schema, schema)).fetchall()
        pk = set(keys)
        fk = {(t,c): (rt,rc) for t,c,rt,rc in fks}
        tables: dict[str, list] = {}
        for t,c,kind,nullable in rows:
            tables.setdefault(t, []).append(Column(c, kind.upper(), nullable == "NO", (t,c) in pk, fk.get((t,c))))
        if len(tables) > 30 or sum(map(len,tables.values())) > 300:
            raise QueryError("Configured schema is too large for this workspace (30 tables / 300 columns).")
        return Schema([Table(name, cols) for name,cols in tables.items()])

    def run(self, statement, row_cap=500, timeout_s=5.0):
        statement = validate_postgres(statement, self.schema_name, self.schema.table_names())
        row_cap, timeout_s = min(10_000,max(1,int(row_cap))), min(60,max(0.01,float(timeout_s)))
        start = time.monotonic()
        try:
            with self.conn.transaction():
                self.conn.execute("SET TRANSACTION READ ONLY")
                self.conn.execute("SELECT set_config('statement_timeout', %s, true)", (str(int(timeout_s*1000)),))
                self.conn.execute(pgsql.SQL("SET LOCAL search_path TO pg_catalog, {}").format(pgsql.Identifier(self.schema_name)))
                # Named server cursor avoids materializing arbitrarily many rows client-side.
                with self.conn.cursor(name="t2s_" + uuid.uuid4().hex) as cur:
                    cur.execute(statement)
                    rows = cur.fetchmany(row_cap + 1)
                    columns = [d.name for d in (cur.description or [])]
            return QueryResult(columns, [tuple(map(_value,r)) for r in rows[:row_cap]],
                               len(rows)>row_cap,time.monotonic()-start)
        except psycopg.errors.QueryCanceled as exc:
            raise QueryTimeout(f"query exceeded the {timeout_s:g}s statement time limit") from exc
        except psycopg.Error as exc:
            raise QueryError(str(exc).splitlines()[0]) from exc

    def close(self):
        self.conn.close()
