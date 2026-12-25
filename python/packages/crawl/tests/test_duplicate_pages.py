from datetime import UTC, datetime

import pytest
from tsp.crawl import Page, identity_key, resolve_duplicates
from tsp.crawl.page import content_hash

BODY = "The registry publishes the fee schedule here. " * 8


def page(url, text=BODY, canonical=None):
    return Page(
        url=url,
        final_url=url,
        status=200,
        title=None,
        markdown=text,
        links=[],
        content_hash=content_hash(text),
        etag=None,
        last_modified=None,
        fetched_at=datetime.now(UTC),
        content_type="text/html",
        fetcher="t",
        canonical_url=canonical,
    )


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("https://a.org/fees", "https://a.org/fees/"),
        ("https://a.org/fees?utm_source=x&utm_medium=y", "https://a.org/fees"),
        ("https://a.org/fees/index.html", "https://a.org/fees"),
        ("https://www.a.org/fees", "https://a.org/fees"),
        ("http://a.org/fees", "https://a.org/fees"),
        ("https://A.org:443/fees#top", "https://a.org/fees"),
        ("https://a.org/?b=2&a=1", "https://a.org/?a=1&b=2"),
        ("https://a.org/index.php", "https://a.org/"),
    ],
)
def test_variants_that_never_change_content_share_a_key(a, b):
    assert identity_key(a) == identity_key(b)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("https://a.org/fees", "https://a.org/Fees"),
        ("https://a.org/fees?page=2", "https://a.org/fees"),
        ("https://a.org/fees", "https://b.org/fees"),
    ],
)
def test_real_differences_keep_keys_apart(a, b):
    assert identity_key(a) != identity_key(b)


def test_declared_mirror_maps_to_the_main_host():
    mirrors = {"old.a.org": "a.org"}
    assert identity_key("https://old.a.org/x", mirrors) == identity_key("https://a.org/x")


def test_rel_canonical_groups_pages_and_keeps_the_canonical_one():
    main = page("https://a.org/fees", canonical="https://a.org/fees")
    print_view = page("https://a.org/fees?print=1", text="x" * 10, canonical="https://a.org/fees")
    tracked = page("https://a.org/fees?utm_campaign=z", canonical="/fees")
    groups = resolve_duplicates([print_view, tracked, main])
    assert len(groups) == 1 and groups[0].reason == "canonical"
    assert groups[0].keep is main and {id(p) for p in groups[0].others} == {
        id(print_view),
        id(tracked),
    }


def test_a_cross_host_canonical_is_ignored_unless_the_host_is_a_declared_mirror():
    a = page("https://a.org/fees", text=BODY + "A")
    b = page("https://b.org/fees", text=BODY + "B", canonical="https://a.org/fees")
    assert resolve_duplicates([a, b]) == []
    groups = resolve_duplicates([a, b], mirrors={"b.org": "a.org"})
    assert len(groups) == 1 and groups[0].keep is a


def test_same_address_variants_prefer_https_without_a_query():
    https = page("https://a.org/fees/")
    http = page("http://www.a.org/fees")
    (group,) = resolve_duplicates([http, https])
    assert group.reason == "same address" and group.keep is https


def test_identical_content_on_different_addresses_is_grouped_last():
    one = page("https://a.org/news/1")
    two = page("https://a.org/archive/news-1")
    other = page("https://a.org/news/2", text="Different text. " * 20)
    (group,) = resolve_duplicates([two, one, other])
    assert group.reason == "same content" and group.keep is one and group.others == [two]


def test_short_pages_are_not_grouped_by_content():
    assert (
        resolve_duplicates(
            [page("https://a.org/x", "Not found"), page("https://a.org/y", "Not found")]
        )
        == []
    )
