import sqlite3
import time

import pytest

from t2s.db import connect_readonly, introspect
from t2s.executor import QueryError, QueryTimeout, run_query
from t2s.safety import UnsafeSQLError, validate_select_only


def test_schema_tables_columns_and_foreign_keys(db):
    s = introspect(db)
    assert s.table_names() == {"Artist", "Album", "Sale"}
    assert s.column_names("Album") == {"AlbumId", "Title", "ArtistId"}
    text = s.to_prompt()
    assert "Album(AlbumId INTEGER PK, Title TEXT NOT NULL, ArtistId INTEGER FK->Artist.ArtistId" in text
    assert "AlbumId INTEGER FK->Album.AlbumId" in text  # implicit reference to the PK is resolved
    assert "-- 3 rows" in text


@pytest.mark.parametrize("sql", [
    "SELECT * FROM Artist",
    "select name from artist;",
    "WITH x AS (SELECT 1 AS a) SELECT a FROM x",
    "SELECT 'drop table users' AS note",               # keyword inside a string literal
    "SELECT Name AS \"delete\" FROM Artist",            # keyword inside a quoted identifier
    "SELECT replace(Name, 'A', 'B') FROM Artist",       # REPLACE() the function is fine
    "-- hello\nSELECT 1",
])
def test_safe_queries_pass(sql):
    assert validate_select_only(sql)


@pytest.mark.parametrize("sql", [
    "", "   ", ";",
    "DROP TABLE Artist",
    "DELETE FROM Artist",
    "UPDATE Artist SET Name='x'",
    "INSERT INTO Artist VALUES (9,'x')",
    "SELECT 1; DROP TABLE Artist",
    "SELECT 1; SELECT 2",
    "PRAGMA table_info(Artist)",
    "ATTACH DATABASE 'x.db' AS x",
    "WITH x AS (SELECT 1) DELETE FROM Artist",
    "SELECT 1 /* hidden */ ; DELETE FROM Artist",
    "REPLACE INTO Artist VALUES (1,'x')",
    "CREATE TABLE t(a)",
    "SELECT load_extension('x')",
])
def test_unsafe_queries_rejected(sql):
    with pytest.raises(UnsafeSQLError):
        validate_select_only(sql)


def test_comment_cannot_hide_a_second_statement():
    with pytest.raises(UnsafeSQLError):
        validate_select_only("SELECT 1; -- harmless\nDROP TABLE Artist")


def test_authorizer_blocks_writes_even_if_gate_is_bypassed(db):
    conn = connect_readonly(db)
    for stmt in ("DELETE FROM Artist", "DROP TABLE Artist", "PRAGMA table_info(Artist)"):
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(stmt)
    assert conn.execute("SELECT COUNT(*) FROM Artist").fetchone()[0] == 3


def test_connection_is_read_only_at_file_level(db):
    conn = connect_readonly(db, guarded=False)
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("DELETE FROM Artist")


def test_row_cap_truncates(db):
    conn = connect_readonly(db)
    r = run_query(conn, "SELECT * FROM Sale", row_cap=2)
    assert r.n_rows == 2 and r.truncated
    r = run_query(conn, "SELECT * FROM Sale", row_cap=5)
    assert r.n_rows == 5 and not r.truncated


def test_timeout_stops_runaway_query(db):
    conn = connect_readonly(db)
    start = time.monotonic()
    with pytest.raises(QueryTimeout):
        run_query(conn, "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n) SELECT COUNT(*) FROM n", timeout_s=0.5)
    assert time.monotonic() - start < 5
    assert run_query(conn, "SELECT 1").rows == [(1,)]  # connection still usable afterwards


def test_sql_error_is_reported(db):
    conn = connect_readonly(db)
    with pytest.raises(QueryError, match="no such column"):
        run_query(conn, "SELECT nope FROM Artist")
