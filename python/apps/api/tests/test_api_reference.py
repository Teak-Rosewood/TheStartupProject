"""The API reference page (docs/api/reference.md) generated from the OpenAPI schema."""

import json
import re

from tsp_api import reference


def _schema() -> dict:
    return json.loads(reference.DEFAULT_SCHEMA.read_text())


def test_committed_reference_matches_the_schema():
    assert reference.DEFAULT_OUT.read_text() == reference.render(_schema()), (
        "docs/api/reference.md is out of date; run `make api-client` and commit it"
    )


def test_every_route_and_schema_has_a_section():
    schema = _schema()
    page = reference.render(schema)
    headings = set(re.findall(r"^#+ (.+)$", page, flags=re.M))
    for path, ops in schema["paths"].items():
        for method in ops:
            if method in reference.METHODS:
                assert f"{method.upper()} {path}" in headings, (method, path)
    for name in schema["components"]["schemas"]:
        assert name in headings, name


def test_every_link_in_the_page_lands_on_a_heading():
    page = reference.render(_schema())
    slugs = [reference.slug(h) for h in re.findall(r"^#+ (.+)$", page, flags=re.M)]
    assert len(slugs) == len(set(slugs)), "two headings share an anchor"
    targets = set(re.findall(r"\]\(#([^)]+)\)", page))
    assert targets, "no links at all"
    assert targets <= set(slugs), targets - set(slugs)


def test_types_read_as_words():
    t = reference.type_of
    assert t({"anyOf": [{"type": "null"}, {"type": "string", "format": "uuid"}]}) == (
        "string (uuid) or null"
    )
    assert t({"type": "array", "items": {"$ref": "#/components/schemas/ItemOut"}}) == (
        "array of [ItemOut](#itemout)"
    )
    assert t({"type": "object", "additionalProperties": {"type": "integer"}}) == (
        "object of integer"
    )
    assert t({"enum": ["a", "b"]}) == 'one of `"a"`, `"b"`'
    assert t({}) == "any"


def test_limits_and_defaults_are_listed_and_table_cells_stay_whole():
    note = reference.notes(
        {
            "anyOf": [{"type": "string", "maxLength": 200, "pattern": "^a|b$"}, {"type": "null"}],
            "default": "x",
            "description": "Two\nlines",
        }
    )
    assert note == 'Two lines; at most 200 characters; matches `^a\\|b$`; default `"x"`'


def test_a_product_can_render_its_own_schema(tmp_path):
    schema = {
        "openapi": "3.1.0",
        "info": {"title": "Mine", "version": "1.0"},
        "paths": {
            "/api/things": {
                "get": {
                    "summary": "List",
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/Thing"}
                                }
                            },
                        }
                    },
                }
            }
        },
        "components": {
            "schemas": {
                "Thing": {
                    "type": "object",
                    "properties": {"id": {"type": "string"}},
                    "required": ["id"],
                }
            }
        },
    }
    src = tmp_path / "openapi.json"
    src.write_text(json.dumps(schema))
    out = tmp_path / "ref.md"
    assert reference.main(["--schema", str(src), "--out", str(out)]) == 0
    page = out.read_text()
    assert "Mine 1.0: 1 routes, 1 schemas." in page
    assert "### GET /api/things" in page
    assert "| `id` | string | yes |  |" in page
    assert reference.main(["--schema", str(src), "--out", str(out), "--check"]) == 0
    out.write_text("stale")
    assert reference.main(["--schema", str(src), "--out", str(out), "--check"]) == 1
