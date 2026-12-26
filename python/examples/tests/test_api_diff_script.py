import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("api_diff", ROOT / "scripts" / "api_diff.py")
assert spec and spec.loader
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)


def op(summary="s", params=(), ok="Thing"):
    return {
        "summary": summary,
        "operationId": summary,
        "parameters": [{"name": p, "in": "query"} for p in params],
        "responses": {"200": {"content": {"application/json": {"schema": {"$ref": ok}}}}},
    }


OLD = {"paths": {"/a": {"get": op()}, "/b": {"get": op(), "post": op()}, "/gone": {"get": op()}}}
NEW = {
    "paths": {
        "/a": {"get": op(summary="reworded")},  # only the text changed
        "/b": {"get": op(params=["page"]), "post": op(ok="Other")},
        "/new": {"put": op()},
    }
}


def test_added_removed_and_changed_routes_are_listed_and_wording_is_ignored():
    got = api.diff(OLD, NEW)
    assert got["added"] == ["PUT /new"]
    assert got["removed"] == ["GET /gone"]
    assert got["changed"] == ["GET /b (parameters)", "POST /b (responses)"]


def test_the_report_is_markdown_with_counts():
    text = api.render(api.diff(OLD, NEW))
    assert "### Routes added (1)\n\n- `PUT /new`" in text and "### Routes changed (2)" in text
    assert api.render(api.diff(OLD, OLD)).count("- none") == 3


def test_a_schema_file_path_is_read_as_a_file(tmp_path):
    f = tmp_path / "old.json"
    f.write_text(json.dumps(OLD))
    assert api.load(str(f)) == OLD


def test_the_working_tree_schema_against_itself_has_no_changes():
    schema = ROOT / api.SCHEMA
    assert api.diff(api.load(str(schema)), api.load(str(schema))) == {
        "added": [],
        "removed": [],
        "changed": [],
    }
