"""Run a real Streamlit script with a scripted model; no live LLM is needed in CI."""
from streamlit.testing.v1 import AppTest
from pathlib import Path
from t2s.accounts import Store

ROOT=Path(__file__).resolve().parent.parent
def test_login_query_audit_signout(tmp_path,monkeypatch):
    monkeypatch.setenv("T2S_DEMO","1")
    monkeypatch.setenv("T2S_RUNTIME_DIR",str(tmp_path))
    app=AppTest.from_file(str(ROOT/"app.py"),default_timeout=45).run()
    assert not app.exception
    app.radio[0].set_value("Create account").run()
    app.text_input[0].set_value("testuser")
    app.text_input[1].set_value("my-strong-password-012")
    app.text_input[2].set_value("my-strong-password-012")
    app.button[0].click().run()
    assert not app.exception and "user_id" in app.session_state
    next(b for b in app.button if b.label=="Who are the top 5 customers by total spending?").click().run()
    assert not app.exception
    assert any("first row" in s.value for s in app.success)
    records=Store(tmp_path).history(app.session_state["user_id"])
    assert len(records)==1 and records[0]["status"]=="ok" and len(records[0]["attempts"])==2
    next(b for b in app.button if b.label=="Sign out").click().run()
    assert not app.exception and "user_id" not in app.session_state
