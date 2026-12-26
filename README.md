# Text-to-SQL Data Analyst Agent

An authenticated, local-first analytics workspace. Ask questions in English, generate a read-only SQL query, execute it against your own data, inspect the repair trace and view or export the result. Supports SQLite, CSV/Excel uploads and a restricted administrator-configured PostgreSQL schema.

![Original Chinook demonstration (scripted model)](docs/demo.gif)

The original GIF uses the previous interface and a scripted stand-in. The current application includes a sign-in screen, dataset management and audit history; it can use a real local Ollama model. The demo is not a real-model benchmark.

## Benchmark Results

Evaluated on 27 natural-language SQL questions using
two locally hosted LLMs with self-correction enabled.

| Metric | Llama 3.2 | Phi-3 |
|---|---:|---:|
| First-attempt accuracy | 70.4% | 55.6% |
| Final execution accuracy | 70.4% | 66.7% |
| Error recovery rate | 0% | 50% |
| Average latency | 17.3s | 49.3s |

Passed 84 automated tests on Windows and Linux,
including SQLite and PostgreSQL integration tests.

Full evaluation reports are available in
[docs/benchmarks](docs/benchmarks).

## Features

- **Two SQL engines:** SQLite and PostgreSQL with dialect-specific prompts and adapters.
- **Import datasets:** CSV or Excel files/sheets become named tables in a private SQLite database. Up to 10 MB combined, 50,000 rows total, 80 columns/table, 10 tables and 5 datasets/user.
- **Account isolation:** local accounts, salted PBKDF2-HMAC-SHA256 password hashes (600,000 iterations), temporary lockout after repeated invalid attempts, owner-scoped data and history.
- **Query execution:** SQL-only validation, database read-only controls and time/row limits.
- **Self-correction:** model retries receive exact database errors, rejection reasons and empty-result feedback.
- **Audit history:** recent 500 records per account, including SQL, source, model, attempt outcomes and elapsed time; export as JSON or clear history.
- **Charts and export:** choose readable category labels, plot result data and export JSON. Optional AI-written prose summary; disable it to avoid a second model call on CPU.
- **Evaluation:** 27-question Chinook benchmark, execution accuracy and repair rate, first-vs-final attempt. Incremental reports are saved after each question.

## Run on Windows (Command Prompt)

Install Python 3.12 and Ollama. Docker Desktop is optional for the PostgreSQL demo. Use Python from the virtual environment directly; no PowerShell activation script is needed.

```cmd
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --no-cache-dir -r requirements.txt
.venv\Scripts\python.exe scripts/get_chinook.py
.venv\Scripts\python.exe -m pytest -q -rs
```

If you have already set up the previous version, reuse its `.venv` and downloaded database: only rerun pip to install additional packages.

Start Ollama in a separate terminal (`ollama serve` if it is not already running), then:

```cmd
ollama list
set OLLAMA_MODEL=llama3.2:latest
.venv\Scripts\python.exe -m streamlit run app.py
```

Open **http://localhost:8501**. Create an account with a password of at least 12 characters and log in. On the Analyze tab, select Chinook and ask “Who are the top 5 customers by total spending?” Enable AI-written summary if you want model-generated prose; the default is a deterministic result preview.

For a user-upload test, open **My datasets**, upload `samples/sales.csv` as a dataset named Sales, then select it in Analyze and ask **“What is the total revenue for each region?”**. Verify the result in Query history, and a second account cannot see the uploaded dataset or audit history.

For macOS/Linux, use `python3 -m venv .venv`, `.venv/bin/python` in place of the Windows Python path, and `export OLLAMA_MODEL=llama3.2:latest`.

## PostgreSQL demo

A separate Docker Compose file starts PostgreSQL 16 with synthetic retail data. This is unrelated to any employer's data. The container binds only to localhost port 15433 and creates a restricted `analytics_reader` role. Its sample credentials are intentionally for local development only.

```cmd
docker compose -f docker-compose.pg.yml up -d
docker compose -f docker-compose.pg.yml ps
set "T2S_POSTGRES_DSN=postgresql://analytics_reader:local_demo_reader@127.0.0.1:15433/analytics_demo"
set T2S_POSTGRES_SCHEMA=analytics
set OLLAMA_MODEL=llama3.2:latest
.venv\Scripts\python.exe -m streamlit run app.py
```

Choose “Configured PostgreSQL” in the data-source selector and try **“Which product category has the highest total revenue?”** or inspect the database schema. The demo has 15 orders, 5 products and 5 customers.

To run the PostgreSQL integration tests as well:

```cmd
set "TEST_POSTGRES_DSN=postgresql://analytics_reader:local_demo_reader@127.0.0.1:15433/analytics_demo"
set REQUIRE_POSTGRES=1
.venv\Scripts\python.exe -m pytest -q -rs
```

Stop the demo without deleting its data with `docker compose -f docker-compose.pg.yml down`. PostgreSQL options are supplied by the server operator via environment variables, not by browser users. Use a dedicated, least-privilege reader; only configure a vetted schema with trusted ordinary tables and data that every logged-in user is allowed to read.

## Model evaluation

The benchmark has 27 fixed questions on Chinook with hand-written gold SQL. It compares execution results rather than SQL string equality. Results are tolerant of column order, permitted extra columns, row order where requested, and numeric rounding. It can measure error recovery, but cannot repair every silently incorrect query.

Start with a 5-question real-model smoke evaluation:

```cmd
.venv\Scripts\python.exe -m eval.run_eval --model llama3.2:latest --limit 5 --retries 1
```

Then run the full benchmark (may take a long time on CPU):

```cmd
.venv\Scripts\python.exe -m eval.run_eval --model llama3.2:latest --retries 2
```

Run a baseline with `--no-correction` to compare with repair enabled. Use `--offset` and `--limit` for slices; never describe a slice as the full benchmark. By default the harness measures SQL generation, repair and execution only, omitting the optional second summary call. `--with-summary` includes that latency. Each finished question is saved to the same report, making a partial run recoverable for inspection. The JSON explicitly records whether all selected questions completed.

The scripted harness check is:

```cmd
.venv\Scripts\python.exe -m eval.run_eval --dry-run
```

This checks benchmark accounting; **it is not model accuracy**. Real-model benchmark results must be measured on the actual Ollama model. Reports under `eval/results/` are ignored by Git; review before publishing any real results.

## Architecture

```mermaid
flowchart TD
 U[User account] --> S[Select owned dataset or configured sample]
 S --> I[Schema introspection and dialect-aware prompt]
 I --> L[Local Ollama LLM]
 L --> G[SQL safety validation]
 G -->|Rejected| R[Bounded repair loop]
 G -->|Accepted| E[Read-only engine / timeout / row limit]
 E -->|Error or empty| R
 R --> L
 E -->|Success| V[Table / chart / optional summary]
 V --> H[Owner-scoped audit history]
 R --> H
```

### Data and safety boundaries

- SQLite: file URI opened read-only, SQLite authorizer disallows non-read actions, progress handler aborts long queries, row cap. Uploaded CSV/Excel values are imported into separate account-owned databases.
- PostgreSQL: SQLGlot AST validation restricts SELECT/CTE/set queries, physical tables and a conservative list of analytical functions; disallows other schemas, writes, locks, unknown functions and table-valued functions. Dedicated database reader plus read-only transaction, restricted search path, server-side cursor, statement timeout and result cap. The validation is defense in depth, not a substitute for least-privilege database grants.
- Accounts and audit data live outside the analytics database in `runtime/workspace.sqlite`; uploads are stored under `runtime/datasets/`. Queries and their attempt traces can contain sensitive text. Query results and DB credentials are not saved in the audit table. Runtime files are Git-ignored. User ownership is enforced server-side; the PostgreSQL sample is explicitly shared.
- Ollama uses the configured `OLLAMA_HOST` (localhost by default). Schema and question go to that service; only when an AI-written summary is enabled does a result preview go to it. Do not configure an untrusted remote model service.

## Testing and deployment notes

`python -m pytest -q` covers the original SQLite/LLM/benchmark behavior, account isolation, dataset imports, audit logging, PostgreSQL SQL policy, and a Streamlit login-to-query demo smoke test. Live PostgreSQL integration tests require `TEST_POSTGRES_DSN`; without it they are explicitly skipped. CI runs SQLite/auth/UI tests on Windows and Linux and PostgreSQL integration tests with PostgreSQL 16 on Linux. Scripted test models do not measure real model accuracy.

This is a **local-first, portfolio application, not an independently security-audited production service**. The Streamlit config binds to loopback by default. Before exposing to the public internet, add HTTPS, externally managed identity/session protection, rate/quota limits, secure secret management, storage isolation/backups, operational monitoring and a provisioned model service. The internal auth is intended for trusted local use, has no email verification/password reset and is not a replacement for a hardened identity provider. Set `T2S_ALLOW_REGISTRATION=0` after creating a local account if you do not want other signups. With no users, the first account can still be created for setup. For deployment, never grant the model account production database privileges. Use synthetic/public data only for the shared sample.

The app can be exercised without Ollama with `set T2S_DEMO=1` before starting Streamlit (scripted sample questions only; visibly labelled). Clear it with `set T2S_DEMO=` to return to a real LLM.

## Source layout

- `app.py` — Streamlit workspace
- `t2s/agent.py`, `prompts.py`, `llm.py` — Agent and model calls
- `t2s/backends.py`, `db.py`, `safety.py`, `executor.py` — SQL backends and query controls
- `t2s/accounts.py`, `datasets.py` — Account store, private imports, audit history
- `postgres/init.sql`, `docker-compose.pg.yml` — Synthetic PostgreSQL demo
- `eval/` — Benchmark, reports, comparison logic
- `tests/` — Unit, integration and scripted UI tests
