import pytest

pytest.importorskip("sqladmin")
from tsp.sources.admin import SOURCE_VIEWS, CheckView, RunView, SourceView  # noqa: E402


def test_views_keep_the_identity_staff_roles_grant_on():
    # sqladmin would otherwise name them after the model class ("run", "check"): too generic to grant on.
    assert [v.identity for v in SOURCE_VIEWS] == ["source", "source-run", "source-check"]
    assert (SourceView.identity, RunView.identity, CheckView.identity) == (
        "source",
        "source-run",
        "source-check",
    )
    assert len({v.identity for v in SOURCE_VIEWS}) == len(SOURCE_VIEWS)


def test_the_health_page_is_a_view_with_its_own_identity():
    from tsp.sources.admin import make_health_page

    page = make_health_page(object())
    assert page.name == "Source health" and issubclass(page, __import__("sqladmin").BaseView)
    assert page is not make_health_page(object())  # one class per database
