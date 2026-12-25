import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient

HERE = Path(__file__).resolve().parents[1] / "quickstart"


def _app():
    spec = importlib.util.spec_from_file_location("quickstart_app", HERE / "app.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_plans_and_gst_quote():
    c = TestClient(_app().app)
    assert [p["code"] for p in c.get("/plans").json()] == ["pro_monthly", "credits_100"]
    same = c.get("/quote/pro_monthly").json()
    assert (
        same["supply"] == "intra_state" and same["cgst"] == same["sgst"] and same["total"] == 99900
    )
    other = c.get("/quote/pro_monthly", params={"buyer_state": "27"}).json()
    assert other["supply"] == "inter_state" and other["igst"] > 0 and other["total"] == 99900
    assert c.get("/quote/nope").status_code == 404


def test_ask_goes_through_the_ai_client():
    c = TestClient(_app().app)
    r = c.post("/ask", params={"question": "hi"})
    assert r.json() == {"answer": "You asked: hi"}
    assert c.post("/ask", params={"question": "hi"}, headers={"x-role": "guest"}).status_code == 403


def test_the_app_stays_under_100_lines():
    assert len((HERE / "app.py").read_text().splitlines()) < 100
