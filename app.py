"""Authenticated Streamlit workspace: natural language analytics for SQLite and PostgreSQL."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
from t2s import Agent, LLMError, OllamaLLM
from t2s.accounts import AccountError, Store
from t2s.backends import PostgresBackend, SQLiteBackend
from t2s.datasets import DatasetError, import_dataset
from t2s.demo import DEMO_QUESTIONS, DemoLLM
from t2s.hints import CHINOOK_HINTS

ROOT = Path(__file__).resolve().parent
DEMO = os.getenv("T2S_DEMO") == "1"
CHINOOK = ROOT / "data" / "Chinook.sqlite"
PG_DSN = os.getenv("T2S_POSTGRES_DSN")
PG_SCHEMA = os.getenv("T2S_POSTGRES_SCHEMA", "analytics")
EXAMPLES = ["Who are the top 5 customers by total spending?",
            "What was the total revenue for each month of 2023?",
            "Which artist has generated the most revenue?",
            "How many tracks does each genre have?"]
PG_EXAMPLES = ["Which product category has the highest total revenue?",
               "Show monthly revenue", "Which customers have placed the most orders?"]

st.set_page_config(page_title="Text-to-SQL Analyst", page_icon="🔎", layout="wide")
st.title("Text-to-SQL Analyst")
store = Store(os.getenv("T2S_RUNTIME_DIR", str(ROOT / "runtime")))

def gate():
    if st.session_state.get("user_id"):
        return
    st.caption("Sign in to keep your uploaded datasets and query history separate.")
    allow_signup = os.getenv("T2S_ALLOW_REGISTRATION", "1") == "1" or not store.has_users()
    mode = st.radio("Account", ["Sign in", "Create account"] if allow_signup else ["Sign in"],
                    horizontal=True)
    with st.form("account", clear_on_submit=True):
        username = st.text_input("Username", max_chars=40)
        password = st.text_input("Password", type="password", max_chars=128)
        confirm = st.text_input("Confirm password", type="password", max_chars=128) if mode=="Create account" else None
        submitted = st.form_submit_button(mode, type="primary")
    if submitted:
        try:
            if mode=="Create account":
                if password != confirm:
                    raise AccountError("Passwords do not match.")
                uid = store.register(username, password)
            else:
                uid = store.authenticate(username, password)
                if not uid:
                    raise AccountError("Invalid username or password, or account temporarily locked.")
            st.session_state.clear()
            st.session_state["user_id"] = uid
            st.session_state["username"] = username.strip().lower()
            st.rerun()
        except AccountError as exc:
            st.error(str(exc))
    st.stop()

gate()
owner = st.session_state["user_id"]
with st.sidebar:
    st.write(f"Signed in as **{st.session_state['username']}**")
    if st.button("Sign out", width="stretch"):
        st.session_state.clear()
        st.rerun()
    st.divider()
    st.subheader("Query settings")
    model = "Scripted demo" if DEMO else st.text_input("Ollama model", os.getenv("OLLAMA_MODEL", "llama3.2:latest"))
    if DEMO:
        st.warning("Scripted demo, not a real LLM. Only the sample dataset is supported.")
    else:
        llm = OllamaLLM(model, num_ctx=4096, timeout=300)
        healthy, message = llm.healthcheck()
        (st.success if healthy else st.error)(message)
    retries = st.slider("Self-correction retries", 0, 5, 2)
    self_correct = st.toggle("Self-correction", value=True)
    row_cap = st.number_input("Maximum result rows", 10, 10_000, 500, step=50)
    timeout_s = st.number_input("Query timeout (seconds)", 1.0, 60.0, 5.0)
    ai_summary = st.toggle("AI-written summary", value=False, help="Adds a second model call; slower on CPU. Result tables always remain available.")
    st.caption("Uploaded data stays in this server's workspace. The configured model receives schema and questions; with AI summary enabled it also receives a result preview.")

datasets = store.datasets(owner)
sources = {"chinook": "Chinook sample · SQLite"}
if not DEMO:
    sources.update({d["id"]: f"{d['label']} · SQLite ({d['id'][:6]})" for d in datasets})
    if PG_DSN:
        sources["postgres"] = "Configured PostgreSQL · shared read-only schema"

def backend_for(source):
    if source=="postgres":
        return PostgresBackend(PG_DSN, PG_SCHEMA)
    path = CHINOOK if source=="chinook" else store.dataset_path(owner, source)
    return SQLiteBackend(path)

analyze, upload, history = st.tabs(["Analyze", "My datasets", "Query history"])
with analyze:
    source = st.selectbox("Data source", tuple(sources), format_func=sources.get, key="source")
    if source=="chinook" and not CHINOOK.exists():
        st.warning("Download the sample database: python scripts/get_chinook.py")
    if source=="postgres":
        st.caption("Shared administrator-configured schema. Use only data that all signed-in users are permitted to read.")
    if st.button("Inspect database schema"):
        try:
            backend = backend_for(source)
            try:
                st.code(backend.schema.to_prompt(), language="text")
            finally:
                backend.close()
        except Exception as exc:
            st.error(f"Could not inspect this data source: {type(exc).__name__}. Check server configuration.")
    examples = (DEMO_QUESTIONS if DEMO else EXAMPLES) if source=="chinook" else (PG_EXAMPLES if source=="postgres" else ["Show the number of rows in each table", "Show the top 5 rows from the main table"])
    def pick(q):
        st.session_state["question"] = q
        st.session_state["example_clicked"] = True
    cols = st.columns(len(examples))
    for col, q in zip(cols, examples):
        col.button(q, on_click=pick, args=(q,), width="stretch")
    with st.form("query"):
        question = st.text_area("Your question", key="question", max_chars=2000,
                                placeholder="Ask a question about the selected dataset.", height=90)
        submitted = st.form_submit_button("Run analysis", type="primary")
    if (submitted or st.session_state.pop("example_clicked", False)) and question.strip():
        t0 = time.monotonic()
        st.session_state.pop("last_result", None)
        agent = None
        try:
            if not DEMO and not healthy:
                raise LLMError("Ollama is not ready. Start Ollama and select an installed model.")
            backend = backend_for(source)
            try:
                agent = Agent(None, DemoLLM() if DEMO else llm, backend=backend, max_retries=retries,
                              row_cap=int(row_cap), timeout_s=float(timeout_s), self_correct=self_correct,
                              hints=CHINOOK_HINTS if source=="chinook" else None,
                              summarize_answer=ai_summary or DEMO)
            except Exception:
                backend.close()
                raise
            with st.spinner("Generating and validating SQL..."):
                response = agent.ask(question.strip())
            attempts = [{"index": a.index, "sql": a.sql, "status": a.status, "error": a.error or ""} for a in response.attempts]
            store.log(owner, sources[source], model, question, response.attempts[-1].status,
                      response.sql, attempts, response.seconds)
            st.session_state["last_result"] = (owner, source, response)
        except LLMError as exc:
            store.log(owner, sources[source], model, question, "model_error", seconds=time.monotonic()-t0)
            st.error(str(exc))
        except Exception as exc:
            # Do not expose connection strings/filesystem paths from database setup failures.
            store.log(owner, sources[source], model, question, "error", seconds=time.monotonic()-t0)
            st.error(f"Analysis could not be completed ({type(exc).__name__}). Check the database and model settings.")
        finally:
            if agent:
                agent.close()

    latest = st.session_state.get("last_result")
    if latest and latest[:2] == (owner, source):
        response = latest[2]
        st.subheader("Analysis result")
        (st.success if response.ok else st.error)(response.answer)
        if response.self_corrected:
            st.info(f"Self-correction recovered from {response.attempts[0].status} on attempt {len(response.attempts)}.")
        a,b,c = st.columns(3)
        a.metric("Attempts", len(response.attempts)); b.metric("Rows", response.result.n_rows if response.result else 0)
        c.metric("End-to-end time", f"{response.seconds:.1f}s")
        left,right = st.columns(2)
        with left:
            st.subheader("Generated SQL")
            st.code(response.sql, language="sql")
            with st.expander("Validation & retry trace", expanded=len(response.attempts)>1):
                for attempt in response.attempts:
                    st.write(f"Attempt {attempt.index+1} · {attempt.status}")
                    if attempt.error:
                        st.caption(attempt.error)
                    st.code(attempt.sql, language="sql")
        with right:
            st.subheader("Visualization")
            figure = response.figure()
            if figure:
                st.pyplot(figure)
            else:
                st.caption("No chart for this result shape.")
        if response.result:
            st.subheader("Query result")
            # Dedupe duplicate result aliases for Streamlit's Arrow conversion without changing SQL data.
            names, used = [], set()
            for col in response.result.columns:
                name, i = col, 2
                while name in used:
                    name=f"{col}_{i}"; i+=1
                names.append(name); used.add(name)
            frame = pd.DataFrame(response.result.rows, columns=names)
            st.dataframe(frame, width="stretch", hide_index=True)
            if response.result.truncated:
                st.warning("Result capped; additional rows were not returned.")
            st.download_button("Download results (JSON)", frame.to_json(orient="records", force_ascii=False),
                               file_name="results.json", mime="application/json")

with upload:
    st.subheader("Manage your datasets")
    st.caption("Import CSV files or Excel sheets as tables in a private read-only query workspace. Up to 10 MB, 50,000 rows, 80 columns per table, 10 tables and 5 saved datasets.")
    if DEMO:
        st.info("Dataset analysis requires a real model. Disable T2S_DEMO to use this feature.")
    else:
        with st.form("dataset_upload", clear_on_submit=True):
            label = st.text_input("Dataset name", max_chars=100)
            files = st.file_uploader("CSV / XLSX files", type=["csv","xlsx"], accept_multiple_files=True)
            import_clicked = st.form_submit_button("Import dataset", type="primary")
        if import_clicked:
            try:
                if sum(f.size for f in files)>10*1024**2:
                    raise DatasetError("Combined upload limit is 10 MB.")
                dataset_id = import_dataset(store, owner, label, [(f.name,f.getvalue()) for f in files])
                st.session_state["dataset_notice"] = "Dataset imported. Select it under Analyze."
                st.rerun()
            except (DatasetError, AccountError) as exc:
                st.error(str(exc))
            except Exception as exc:
                st.error(f"Could not import the file ({type(exc).__name__}). Check the file format and column data.")
        if notice:=st.session_state.pop("dataset_notice", None):
            st.success(notice)
    if not datasets:
        st.caption("No uploaded datasets yet.")
    for d in datasets:
        with st.expander(f"{d['label']} · {len(d['summary'])} table(s)"):
            st.dataframe(pd.DataFrame([{"Table":t["table"],"Rows":t["rows"],"Columns":len(t["columns"])} for t in d["summary"]]), hide_index=True)
            confirmed=st.checkbox("Confirm permanent deletion of this dataset", key=f"confirm_{d['id']}")
            if st.button("Delete dataset", key=f"delete_{d['id']}", disabled=not confirmed):
                try:
                    store.delete_dataset(owner,d["id"])
                    st.session_state.pop("source",None)
                    st.session_state.pop("last_result",None)
                    st.rerun()
                except OSError:
                    st.error("Dataset is in use. Try again after completing any running analysis.")

with history:
    st.subheader("Query history & audit trail")
    st.caption("Records your questions, SQL, attempts, statuses and timings. Result rows and database credentials are not stored in history.")
    records = store.history(owner,500)
    if records:
        st.dataframe(pd.DataFrame([{k:r[k] for k in ("created_at","source","question","status","model","seconds")} for r in records]),
                     width="stretch",hide_index=True)
        selected = st.selectbox("Inspect an audit record", records,
                                format_func=lambda r: f"#{r['id']} · {r['question'][:65]} · {r['status']}")
        st.code(selected["sql"] or "-- no SQL generated", language="sql")
        st.json(selected["attempts"])
        st.download_button("Export my audit history (JSON)", json.dumps(records,ensure_ascii=False,indent=2),
                           "query-history.json","application/json")
        if st.checkbox("Confirm deletion of all my query history"):
            if st.button("Clear my history"):
                store.clear_history(owner)
                st.rerun()
    else:
        st.caption("No queries yet. Your analysis attempts will appear here.")
