"""The agent: NL -> SQL -> safe execution -> self-correction -> answer (+ chart spec)."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from . import prompts
from .answer import summarize
from .chart import ChartSpec, choose_chart, render
from .db import Schema
from .backends import Backend, SQLiteBackend
from .executor import QueryError, QueryResult, QueryTimeout, UnsafeSQLError
from .llm import LLM, LLMError


@dataclass
class Attempt:
    index: int
    sql: str
    status: str  # ok | error | unsafe | timeout | empty | null_result
    error: str | None = None
    result: QueryResult | None = None
    seconds: float = 0.0

    @property
    def failed(self) -> bool:
        return self.status != "ok"


@dataclass
class AgentResponse:
    question: str
    ok: bool
    sql: str
    result: QueryResult | None
    answer: str
    attempts: list[Attempt] = field(default_factory=list)
    chart: ChartSpec | None = None
    seconds: float = 0.0

    @property
    def self_corrected(self) -> bool:
        return self.ok and len(self.attempts) > 1 and self.attempts[0].failed

    def figure(self):
        if self.chart and self.result:
            return render(self.chart, self.result.columns, self.result.rows)
        return None


def _problem(result: QueryResult) -> str | None:
    if result.n_rows == 0:
        return "empty"
    if result.n_rows == 1 and all(v is None for v in result.rows[0]):
        return "null_result"
    return None


class Agent:
    def __init__(self, db_path: str | Path | None, llm: LLM, max_retries: int = 3, row_cap: int = 500,
                 timeout_s: float = 5.0, self_correct: bool = True, hints: list[str] | None = None,
                 schema: Schema | None = None, backend: Backend | None = None, summarize_answer: bool = True):
        self.db_path = Path(db_path) if db_path is not None else None
        self.llm = llm
        self.max_retries = max_retries
        self.row_cap = row_cap
        self.timeout_s = timeout_s
        self.self_correct = self_correct
        self.backend = backend or SQLiteBackend(self.db_path, schema)
        self.schema = self.backend.schema
        self.system_prompt = prompts.build_system_prompt(self.schema.to_prompt(), hints, self.backend.dialect)
        self.conn = self.backend.conn  # backward-compatible for SQLite CLI/tests
        self.summarize_answer = summarize_answer

    def close(self) -> None:
        self.backend.close()

    def ask(self, question: str) -> AgentResponse:
        t0 = time.monotonic()
        messages = [{"role": "system", "content": self.system_prompt},
                    {"role": "user", "content": question}]
        attempts: list[Attempt] = []
        budget = self.max_retries + 1 if self.self_correct else 1

        for i in range(budget):
            t1 = time.monotonic()
            raw = self.llm.chat(messages)
            sql = prompts.extract_sql(raw)
            status, error, result, feedback = "ok", None, None, None
            try:
                result = self.backend.run(sql, self.row_cap, self.timeout_s)
                problem = _problem(result)
                if problem == "empty":
                    status, feedback = "empty", prompts.empty_feedback()
                elif problem == "null_result":
                    status, feedback = "null_result", prompts.null_feedback()
            except UnsafeSQLError as e:
                status, error, feedback = "unsafe", str(e), prompts.unsafe_feedback(str(e))
            except QueryTimeout as e:
                status, error, feedback = "timeout", str(e), prompts.timeout_feedback(str(e))
            except QueryError as e:
                status, error, feedback = "error", str(e), prompts.error_feedback(str(e), self.backend.dialect)
            attempts.append(Attempt(i, sql, status, error, result, time.monotonic() - t1))

            if status == "ok" or feedback is None:
                break
            # An unchanged query after an empty/NULL result means the empty answer is genuine.
            if status in ("empty", "null_result") and i > 0 and sql == attempts[i - 1].sql:
                break
            if i == budget - 1:
                break
            messages += [{"role": "assistant", "content": raw}, {"role": "user", "content": feedback}]

        return self._finish(question, attempts, t0)

    def _finish(self, question: str, attempts: list[Attempt], t0: float) -> AgentResponse:
        last = attempts[-1]
        ran = last.result is not None  # query executed (maybe empty)
        ok = last.status in ("ok", "empty", "null_result") and ran
        if last.status == "ok":
            answer = self._answer(question, last)
        elif ran:  # genuine empty/NULL result after retries
            answer = "The query ran but found no matching data for this question."
        else:
            answer = f"I couldn't produce a working query after {len(attempts)} attempt(s). Last problem: {last.error}"
        chart = choose_chart(last.result.columns, last.result.rows) if last.status == "ok" else None
        return AgentResponse(question, ok, last.sql, last.result, answer, attempts, chart, time.monotonic() - t0)

    def _answer(self, question: str, attempt: Attempt) -> str:
        if not self.summarize_answer:
            from .answer import fallback_answer
            return fallback_answer(attempt.result)
        try:
            return summarize(self.llm, question, attempt.sql, attempt.result)
        except LLMError:
            from .answer import fallback_answer
            return fallback_answer(attempt.result)
