import io
import sqlite3
import uuid
import zipfile

import pandas as pd
import pytest

from t2s.accounts import AccountError, Store
from t2s.datasets import DatasetError, import_dataset
from t2s.agent import Agent
from t2s.backends import SQLiteBackend
from t2s.llm import ScriptedLLM
from t2s.chart import choose_chart

@pytest.fixture
def workspace(tmp_path):
    s = Store(tmp_path)
    a = s.register("Alice","strong-password-123")
    b = s.register("Bob","different-password-123")
    return s,a,b

def test_authentication_and_password_storage(workspace):
    s,a,b = workspace
    assert s.authenticate("ALICE","strong-password-123")==a
    assert s.authenticate("Alice","wrong-password") is None
    assert s.authenticate("nobody","strong-password-123") is None
    with s.connect() as cx:
        row = cx.execute("SELECT salt,password_hash FROM users WHERE id=?",(a,)).fetchone()
    assert len(row["salt"])==32 and len(row["password_hash"])==32
    assert b"strong-password" not in row["password_hash"]
    with pytest.raises(AccountError):
        s.register("ALICE","a-different-password")

@pytest.mark.parametrize("name,password",[("x","strong-password-123"),("../abc","strong-password-123"),("good","short")])
def test_reject_invalid_accounts(tmp_path,name,password):
    with pytest.raises(AccountError):
        Store(tmp_path).register(name,password)

def test_lockout(workspace):
    s,a,b=workspace
    for _ in range(5): assert s.authenticate("alice","bad") is None
    assert s.authenticate("alice","strong-password-123") is None
    assert s.authenticate("bob","different-password-123")==b

def test_history_is_owner_scoped(workspace):
    s,a,b=workspace
    s.log(a,"Sales","local","Revenue?","ok","SELECT 1",[{"index":0,"status":"ok","sql":"SELECT 1"}],1.2)
    s.log(b,"Books","local","Books?","error")
    assert s.history(a)[0]["sql"]=="SELECT 1"
    assert s.history(b)[0]["question"]=="Books?"
    assert s.history(a)[0]["attempts"][0]["status"]=="ok"
    s.clear_history(a)
    assert not s.history(a) and len(s.history(b))==1

def test_csv_import_and_agent_query(workspace):
    s,a,b=workspace
    did=import_dataset(s,a,"Sales",[("Orders.csv",b"Order ID,Revenue,Region\n1,100,North\n2,50,West\n")])
    assert s.datasets(a)[0]["summary"][0]["columns"]==["order_id","revenue","region"]
    assert not s.datasets(b)
    with pytest.raises(AccountError):
        s.dataset_path(b,did)
    with pytest.raises(AccountError):
        s.delete_dataset(b,did)
    agent=Agent(None,ScriptedLLM(["SELECT SUM(revenue) AS total FROM orders"]),backend=SQLiteBackend(s.dataset_path(a,did)),summarize_answer=False)
    try:
        response=agent.ask("Revenue?")
        assert response.ok and response.result.rows==[(150,)] and response.answer=="total: 150"
    finally:
        agent.close()
    s.delete_dataset(a,did)
    assert not s.datasets(a)

def test_xlsx_multiple_sheets(workspace):
    s,a,b=workspace
    f=io.BytesIO()
    with pd.ExcelWriter(f,engine="openpyxl") as w:
        pd.DataFrame({"Revenue":[10,20]}).to_excel(w,sheet_name="Sales 2025",index=False)
        pd.DataFrame({"Name":["North","South"]}).to_excel(w,sheet_name="Region",index=False)
    did=import_dataset(s,a,"Workbook",[("book.xlsx",f.getvalue())])
    backend=SQLiteBackend(s.dataset_path(a,did))
    try: assert backend.schema.table_names()=={"sales_2025","region"}
    finally: backend.close()

def test_reject_wrong_type_and_empty(workspace):
    s,a,b=workspace
    for files in [[("bad.sqlite",b"data")],[("empty.csv",b"header\n")]]:
        with pytest.raises(DatasetError):
            import_dataset(s,a,"Bad",files)
    assert not s.datasets(a) and not list(s.datasets_root.iterdir())

def test_normalize_identifiers_and_duplicate_tables(workspace):
    s,a,b=workspace
    did=import_dataset(s,a,"Both",[("1 A.csv",b"SELECT,select,customer-id\n1,2,3\n"),
                                   ("1 A.csv",b"X\n4\n")])
    backend=SQLiteBackend(s.dataset_path(a,did))
    try:
        assert backend.schema.table_names()=={"table_1_a","table_1_a_2"}
        assert backend.schema.column_names("table_1_a")=={"select","select_2","customer_id"}
    finally: backend.close()

def test_chart_prefers_names():
    s=choose_chart(["CustomerId","FirstName","Total"],[(1,"Asha",12),(2,"Vikram",14)])
    assert s.x=="FirstName" and s.ys==["Total"]
