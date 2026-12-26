from t2s.agent import Agent
from t2s.llm import LLMError, ScriptedLLM
from t2s.prompts import ANSWER_TAG, extract_sql


def make(db, sql_replies, **kw):
    """Scripted model: SQL replies in order for SQL calls, a fixed sentence for answer calls."""
    replies = list(sql_replies)

    def fn(messages):
        if ANSWER_TAG in messages[0]["content"]:
            return "Summary sentence."
        return replies.pop(0) if len(replies) > 1 else replies[0]

    llm = ScriptedLLM(fn=fn)
    return Agent(db, llm, **kw), llm


def test_happy_path(db):
    agent, _ = make(db, ["```sql\nSELECT COUNT(*) AS n FROM Artist\n```"])
    r = agent.ask("how many artists?")
    assert r.ok and r.result.rows == [(3,)] and len(r.attempts) == 1
    assert r.answer == "Summary sentence." and not r.self_corrected


def test_recovers_from_sql_error(db):
    agent, llm = make(db, ["SELECT nope FROM Artist", "SELECT COUNT(*) FROM Artist"])
    r = agent.ask("how many artists?")
    assert r.ok and r.self_corrected
    assert [a.status for a in r.attempts] == ["error", "ok"]
    # the error text was fed back to the model
    fed_back = [m["content"] for m in llm.calls[1] if m["role"] == "user"][-1]
    assert "no such column: nope" in fed_back


def test_recovers_from_empty_result(db):
    agent, _ = make(db, ["SELECT * FROM Artist WHERE Name = 'ac/dc'", "SELECT * FROM Artist WHERE Name = 'AC/DC'"])
    r = agent.ask("find AC/DC")
    assert r.ok and r.self_corrected and r.result.n_rows == 1
    assert [a.status for a in r.attempts] == ["empty", "ok"]


def test_genuinely_empty_result_is_accepted_without_looping(db):
    agent, llm = make(db, ["SELECT * FROM Artist WHERE Name = 'Nobody'"], max_retries=5)
    r = agent.ask("find Nobody")
    assert r.ok and r.result.n_rows == 0 and "no matching data" in r.answer
    assert len(r.attempts) == 2  # one retry, then the unchanged query is accepted


def test_unsafe_sql_is_rejected_then_fixed(db):
    agent, _ = make(db, ["DROP TABLE Artist", "SELECT COUNT(*) FROM Artist"])
    r = agent.ask("remove artists")
    assert r.ok and [a.status for a in r.attempts] == ["unsafe", "ok"]
    assert agent.conn.execute("SELECT COUNT(*) FROM Artist").fetchone()[0] == 3


def test_gives_up_after_max_retries(db):
    agent, llm = make(db, ["SELECT nope FROM Artist"], max_retries=2)
    r = agent.ask("q")
    assert not r.ok and len(r.attempts) == 3
    assert "couldn't produce a working query" in r.answer
    assert sum(1 for c in llm.calls if ANSWER_TAG not in c[0]["content"]) == 3


def test_self_correction_can_be_disabled(db):
    agent, _ = make(db, ["SELECT nope FROM Artist", "SELECT 1"], self_correct=False)
    r = agent.ask("q")
    assert not r.ok and len(r.attempts) == 1


def test_answer_falls_back_if_llm_fails_during_summary(db):
    def fn(messages):
        if ANSWER_TAG in messages[0]["content"]:
            raise LLMError("down")
        return "SELECT COUNT(*) AS n FROM Artist"

    r = Agent(db, ScriptedLLM(fn=fn)).ask("q")
    assert r.ok and r.answer == "n: 3"


def test_chart_spec_for_time_series(db):
    agent, _ = make(db, ["SELECT strftime('%Y-%m', SaleDate) AS m, SUM(Amount) AS total FROM Sale GROUP BY m"])
    r = agent.ask("monthly sales")
    assert r.chart.kind == "line" and r.figure() is not None


def test_extract_sql_variants():
    assert extract_sql("```sql\nSELECT 1\n```") == "SELECT 1"
    assert extract_sql("Sure!\n```\nSELECT 2\n```\nDone") == "SELECT 2"
    assert extract_sql("Here you go: SELECT 3 FROM t") == "SELECT 3 FROM t"
    assert extract_sql("```sql\nSELECT 4") == "SELECT 4"
    assert extract_sql("") == ""
