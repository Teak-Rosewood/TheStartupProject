"""The OpenAPI schema the TypeScript client is generated from (js/packages/api-client)."""

import os
from unittest import mock

from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from tsp_api import openapi


def test_committed_schema_matches_the_app():
    current = openapi.DEFAULT_OUT.read_text()
    assert current == openapi.render(openapi.build_schema()), (
        "js/packages/api-client/openapi.json is out of date; run `make api-client` and commit it"
    )


def test_schema_ignores_the_environment(monkeypatch):
    before = openapi.render(openapi.build_schema())
    monkeypatch.setenv("TSP_API_PREFIX", "/elsewhere")
    monkeypatch.setenv("CRAWL_RENDER", "fargate")
    monkeypatch.setenv("CRAWL_RENDER_TOKEN", "t")
    monkeypatch.delenv("PAYWALL_SECRET", raising=False)
    assert openapi.render(openapi.build_schema()) == before


def test_every_optional_router_is_described_and_internal_ones_are_not():
    paths = openapi.build_schema()["paths"]
    for path in (
        "/api/orgs/{org_id}/billing/checkout",  # payments
        "/api/v1/chat/completions",  # AI gateway
        "/api/paywall/status",  # paywall
        "/api/public/cms/corrections",  # public CMS routes
        "/api/engage/items/{item_id}/submission",  # moderated takes
        "/api/cms/items/{item_id}",
    ):
        assert path in paths, path
    assert not [p for p in paths if p.startswith("/api/internal/")]


def test_cms_item_responses_are_typed():
    schema = openapi.build_schema()
    read = schema["paths"]["/api/cms/items/{item_id}"]["get"]["responses"]["200"]
    ref = read["content"]["application/json"]["schema"]["$ref"]
    assert ref == "#/components/schemas/ItemDetail"
    assert "versions" in schema["components"]["schemas"]["ItemDetail"]["properties"]


def test_shadowed_routes_are_left_out():
    """Starlette answers with the first matching route; the schema must describe that one."""
    app = FastAPI()

    @app.get("/me")
    def first() -> dict[str, str]:
        return {"who": "first"}

    @app.get("/me")
    def second() -> list[int]:
        return [2]

    assert TestClient(app).get("/me").json() == {"who": "first"}
    routes = openapi.served_routes(app.routes)
    me = [r for r in routes if r.path == "/me"]
    assert len(me) == 1 and me[0].endpoint is first


def test_public_story_responses_are_typed():
    schema = openapi.build_schema()
    paths = schema["paths"]
    for path, model in (
        ("/api/public/cms/stories", "PublicStoryPage"),
        ("/api/public/cms/stories/{slug}", "PublicStory"),
    ):
        ok = paths[path]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
        assert ok["$ref"] == f"#/components/schemas/{model}"
        assert set(paths[path]) == {"get"}  # read-only
    assert "access" in schema["components"]["schemas"]["PublicStory"]["properties"]


def test_the_sample_app_serves_each_route_once():
    """No route of the app is hidden behind another at the same path and method."""
    with mock.patch.dict(os.environ, openapi.SCHEMA_ENV):
        from tsp_api.main import build_app

        app = build_app()
    keys = [(c.path, m) for c in iter_route_contexts(app.routes) for m in (c.methods or ())]
    assert sorted({k for k in keys if keys.count(k) > 1}) == []
    assert keys.count(("/api/me", "GET")) == 1


def _typed(schema: dict) -> bool:
    if "$ref" in schema:
        return True
    if schema.get("type") == "array":
        return _typed(schema.get("items", {}))
    if "anyOf" in schema:
        return all(_typed(s) for s in schema["anyOf"] if s.get("type") != "null")
    if schema.get("type") == "object":
        extra = schema.get("additionalProperties")
        # A model has properties; a map (``dict[str, bool]``) has typed values. ``dict[str, Any]``
        # has neither, and says nothing about the answer.
        return bool(schema.get("properties")) or (isinstance(extra, dict) and _typed(extra))
    return schema.get("type") in ("string", "integer", "number", "boolean")


def untyped_responses() -> list[str]:
    """Routes whose successful JSON answer is an untyped object."""
    out = []
    for path, ops in openapi.build_schema()["paths"].items():
        for method, op in ops.items():
            for code, resp in op["responses"].items():
                body = resp.get("content", {}).get("application/json", {}).get("schema")
                if code.startswith("2") and body is not None and not _typed(body):
                    out.append(f"{method.upper()} {path}")
    return out


def test_every_json_response_is_typed():
    """A new route must declare a response model (a return annotation is enough), so the generated
    client types its answer. A route that answers ``dict[str, Any]`` fails here."""
    assert untyped_responses() == []


def _ok(path: str, method: str) -> dict:
    return openapi.build_schema()["paths"][path][method]["responses"]["200"]["content"]


def test_responses_name_their_models():
    profile = _ok("/api/orgs/{org_id}/billing/profile", "get")["application/json"]["schema"]
    assert profile["anyOf"][0] == {"$ref": "#/components/schemas/BillingProfile"}
    assert _ok("/api/cms/complaints/{complaint_id}", "get")["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ComplaintDetail"
    }
    assert _ok("/api/cms/complaints/report.csv", "get") == {
        "text/csv": {"schema": {"type": "string"}}
    }
    assert _ok("/api/orgs/{org_id}/vector/search", "post")["application/json"]["schema"] == {
        "$ref": "#/components/schemas/SearchOut"
    }
    chat = _ok("/api/v1/chat/completions", "post")
    assert chat["application/json"]["schema"] == {
        "$ref": "#/components/schemas/GatewayChatResponse"
    }
    assert "text/event-stream" in chat
    assert _ok("/api/v1/retrieve", "post")["application/json"]["schema"] == {
        "$ref": "#/components/schemas/RetrieveResponse"
    }
    ready = openapi.build_schema()["paths"]["/api/ready"]["get"]["responses"]
    assert ready["503"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/Readiness"
    }
