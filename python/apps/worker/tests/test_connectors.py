from urllib.parse import parse_qs, urlsplit

from tsp_worker.connectors import api_url


def test_the_cursor_and_page_token_arrive_as_sent():
    url = api_url("recipes", "2026-01-01T00:00:00+00:00", "a&b=c")
    assert parse_qs(urlsplit(url).query) == {
        "updated_since": ["2026-01-01T00:00:00+00:00"],
        "page": ["a&b=c"],
    }
    assert api_url("recipes", None, None).endswith("/api/recipes")
