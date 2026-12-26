import json
from pathlib import Path

import pytest

from eval.compare import results_match
from eval.oracle import OracleLLM
from eval.run_eval import run_eval
from t2s.agent import Agent
from t2s.chart import choose_chart, render
from t2s.db import connect_readonly
from t2s.executor import run_query
from t2s.safety import validate_select_only

QUESTIONS = json.loads((Path(__file__).resolve().parent.parent / "eval" / "questions.json").read_text(encoding="utf-8"))


def test_chart_selection():
    assert choose_chart(["month", "total"], [("2023-01", 1.0), ("2023-02", 2.0)]).kind == "line"
    assert choose_chart(["year", "n"], [(2021, 3), (2022, 4)]).kind == "line"
    assert choose_chart(["country", "sales"], [("USA", 5.0), ("Canada", 3.0)]).kind == "bar"
    many = [(f"Genre number {i}", i) for i in range(12)]
    assert choose_chart(["genre", "n"], many).kind == "barh"
    assert choose_chart(["n"], [(3,)]) is None
    assert choose_chart(["a", "b"], [("x", "y")]) is None
    assert choose_chart(["x", "y"], [(1.5, 2.5), (2.5, 3.5)]).kind == "scatter"
    # an id column is a label, not a measure
    assert choose_chart(["CustomerId", "total"], [(1, 5.0), (2, 6.0)]).kind == "bar"


def test_render_all_kinds():
    cases = [(["m", "v"], [("2023-01", 1.0), ("2023-02", None), ("2023-03", 3.0)]),
             (["c", "v"], [("a", 1), ("b", 2)]),
             (["c", "v"], [(f"long category name {i}", i) for i in range(40)]),
             (["x", "y"], [(1.0, 2.0), (2.0, 5.0)])]
    for cols, rows in cases:
        spec = choose_chart(cols, rows)
        assert spec and render(spec, cols, rows) is not None


def test_results_match_semantics():
    assert results_match([(1, "a"), (2, "b")], [(2, "b"), (1, "a")])                  # order ignored
    assert not results_match([(1, "a"), (2, "b")], [(2, "b"), (1, "a")], ordered=True)
    assert results_match([("a", 1)], [(1, "a")])                                       # column order ignored
    assert results_match([("Ann", 5.004)], [(5.0,)])                                  # extra column + rounding
    assert not results_match([(1,)], [(2,)])
    assert not results_match([(1,), (2,)], [(1,)])
    assert not results_match([(1,)], [(1, 2)])
    assert results_match([], [])


def test_gold_sql_all_safe_and_nonempty(chinook):
    conn = connect_readonly(chinook)
    ids = set()
    for q in QUESTIONS:
        assert q["id"] not in ids
        ids.add(q["id"])
        validate_select_only(q["gold_sql"])
        assert run_query(conn, q["gold_sql"], row_cap=10_000).n_rows > 0, q["id"]
    assert len(QUESTIONS) >= 25


def test_harness_accounts_for_recovery(chinook):
    qs = QUESTIONS[:6]
    gold = {q["question"]: q["gold_sql"] for q in qs}
    breaks = {qs[0]["question"]: "error", qs[1]["question"]: "empty", qs[2]["question"]: "silent"}
    agent = Agent(chinook, OracleLLM(gold, breaks), max_retries=2)
    s = run_eval(agent, qs, "oracle").summary()
    assert s["n"] == 6
    assert s["accuracy_first_attempt"] == pytest.approx(0.5)  # error, empty and silent-wrong all miss on attempt 1
    assert s["initial_failures"] == 2 and s["recovered"] == 2          # error + empty recovered
    assert s["recovery_rate"] == 1.0
    assert s["accuracy_final"] >= s["accuracy_first_attempt"]


def test_harness_without_correction_does_not_recover(chinook):
    qs = QUESTIONS[:3]
    gold = {q["question"]: q["gold_sql"] for q in qs}
    agent = Agent(chinook, OracleLLM(gold, {qs[0]["question"]: "error"}), self_correct=False)
    s = run_eval(agent, qs, "oracle").summary()
    assert s["initial_failures"] == 1 and s["recovered"] == 0 and s["accuracy_final"] < 1

def test_eval_checkpoint_and_model_error(chinook):
    from t2s.llm import ScriptedLLM, LLMError
    def fail(_):
        raise LLMError("model unavailable")
    agent=Agent(chinook,ScriptedLLM(fn=fail),summarize_answer=False)
    checkpoints=[]
    try:
        report=run_eval(agent,QUESTIONS[:2],"test",checkpoint=lambda r: checkpoints.append(len(r.results)))
        assert checkpoints==[1,2]
        assert report.summary()["accuracy_final"]==0
        assert report.results[0].statuses==["model_error"]
    finally:
        agent.close()
