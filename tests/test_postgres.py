import os
import pytest

from t2s.backends import PostgresBackend, validate_postgres
from t2s.agent import Agent
from t2s.llm import ScriptedLLM
from t2s.safety import UnsafeSQLError
from t2s.executor import QueryError, QueryTimeout

TABLES={"orders","products","customers"}
@pytest.mark.parametrize("statement",[
    "SELECT SUM(amount) FROM orders",
    "SELECT name FROM analytics.customers ORDER BY name",
    "WITH total AS (SELECT SUM(amount) AS n FROM orders) SELECT n FROM total",
    "SELECT date_trunc('month',order_date), SUM(amount) FROM orders GROUP BY 1",
    "SELECT c.name, SUM(o.amount) FROM orders o JOIN customers c ON o.customer_id=c.customer_id GROUP BY c.name",
])
def test_postgres_select_gate(statement):
    assert validate_postgres(statement,"analytics",TABLES)

@pytest.mark.parametrize("statement",[
    "DROP TABLE orders",
    "SELECT 1; SELECT 2",
    "SELECT * INTO stolen FROM orders",
    "WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x",
    "SELECT * FROM pg_catalog.pg_roles",
    "SELECT * FROM other.orders",
    "SELECT * FROM pg_user",
    "SELECT pg_sleep(1)",
    "SELECT pg_catalog.pg_sleep(1)",
    "SELECT set_config('search_path','public',false)",
    "SELECT nextval('orders')",
    "SELECT * FROM generate_series(1,100)",
    "SELECT pg_advisory_lock(1)",
    "SELECT * FROM orders FOR UPDATE",
])
def test_postgres_reject_unsafe(statement):
    with pytest.raises(UnsafeSQLError):
        validate_postgres(statement,"analytics",TABLES)

@pytest.fixture
def pg():
    dsn=os.getenv("TEST_POSTGRES_DSN")
    if not dsn:
        if os.getenv("REQUIRE_POSTGRES")=="1": pytest.fail("TEST_POSTGRES_DSN required.")
        pytest.skip("PostgreSQL demo server not configured.")
    backend=PostgresBackend(dsn)
    yield backend
    backend.close()

def test_postgres_query_and_schema(pg):
    assert pg.schema.table_names()==TABLES
    assert pg.schema.column_names("orders")>={"customer_id","amount"}
    result=pg.run("SELECT SUM(amount) AS revenue FROM orders",500,5)
    assert result.rows==[(780.0,)]
    assert result.columns==["revenue"]
    assert "PostgreSQL" in Agent(None,ScriptedLLM(["SELECT COUNT(*) FROM orders"]),backend=pg,summarize_answer=False).system_prompt

def test_postgres_cap(pg):
    result=pg.run("SELECT * FROM orders ORDER BY order_id",2,5)
    assert len(result.rows)==2 and result.truncated

def test_postgres_self_correction(pg):
    agent=Agent(None,ScriptedLLM(["SELECT typo FROM orders","SELECT COUNT(*) FROM orders"]),backend=pg,summarize_answer=False)
    response=agent.ask("How many orders?")
    assert response.ok and response.self_corrected and response.result.rows==[(15,)]
    assert [a.status for a in response.attempts]==["error","ok"]

def test_postgres_read_only_role(pg):
    # Database permissions reject writes even if the application gate were bypassed.
    import psycopg
    with pytest.raises(psycopg.Error):
        pg.conn.execute("DELETE FROM analytics.orders")
    assert pg.run("SELECT COUNT(*) FROM orders",10,5).rows==[(15,)]

def test_postgres_timeout_and_recovery(pg):
    recursive="WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n) SELECT COUNT(*) FROM n"
    with pytest.raises(QueryTimeout):
        pg.run(recursive,10,0.05)
    assert pg.run("SELECT COUNT(*) FROM ORDERS",10,5).rows==[(15,)]

def test_metadata_keys(pg):
    order=next(t for t in pg.schema.tables if t.name=="orders")
    assert next(c for c in order.columns if c.name=="order_id").pk
    assert next(c for c in order.columns if c.name=="customer_id").fk==("customers","customer_id")
