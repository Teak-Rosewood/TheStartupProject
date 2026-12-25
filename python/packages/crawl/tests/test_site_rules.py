from __future__ import annotations

from pathlib import Path

import pytest
from tsp.crawl import HttpFetcher, RuleError, SiteRules, css_to_xpath
from tsp.crawl.fetch_http import RawResponse

HTML = (Path(__file__).parent / "fixtures" / "portal_story.html").read_text()
RULE = {
    "host": "portal.test",
    "content": ["article.nothing", "div.story-wrap .story-body"],
    "remove": [".newsletter-box", ".related"],
    "title": "h1.headline",
}


def test_css_subset_translates_to_xpath_that_selects_the_right_nodes() -> None:
    import lxml.html

    root = lxml.html.fromstring(
        '<body><div><ul id="a"><li class="x y">1</li><li class="y">2</li></ul>'
        '<p data-k="v1">p</p><a href="https://q.test/z">l</a><section><p>s</p></section></div></body>'
    )

    def pick(sel: str) -> list[str]:
        return [e.text_content() for e in root.xpath(css_to_xpath(sel))]

    assert pick("li") == ["1", "2"] and pick("li.x") == ["1"] and pick("li.y") == ["1", "2"]
    assert pick("ul#a > li.y") == ["1", "2"] and pick("ul li.x.y") == ["1"]
    assert (
        pick("[data-k=v1]") == ["p"]
        and pick('p[data-k^="v"]') == ["p"]
        and pick("p[data-k*=1]") == ["p"]
    )
    assert (
        pick("a[href^=https]") == ["l"]
        and pick("section p") == ["s"]
        and pick("section > p") == ["s"]
    )
    assert pick("ul > p") == [] and pick(".nothing") == []


@pytest.mark.parametrize("bad", ["", "   ", "> li", "ul >", "li[", "li:hover", "a" * 400])
def test_bad_selectors_are_refused(bad: str) -> None:
    with pytest.raises(RuleError):
        css_to_xpath(bad)


def test_rules_validate_hosts_selectors_and_keys() -> None:
    with pytest.raises(RuleError):
        SiteRules.from_config([{"host": "x.test"}])
    with pytest.raises(RuleError):
        SiteRules.from_config([{"host": "x.test", "content": "div", "css": "oops"}])
    with pytest.raises(RuleError):
        SiteRules.from_config([{"host": "x.test", "content": "//div["}])
    rules = SiteRules.from_config(
        [
            {"host": "*.news.test", "content": "main"},
            {"host": "www.news.test", "content": "article"},
        ]
    )
    exact, wild = rules.for_host("www.news.test"), rules.for_host("a.news.test")
    assert exact is not None and exact.content == ("article",)  # exact beats wildcard
    assert wild is not None and wild.content == ("main",)
    assert rules.for_host("news.test") is None and rules.for_host("other.test") is None


def test_extract_cuts_the_content_and_drops_what_the_rule_removes() -> None:
    rules = SiteRules.from_config([RULE])
    got = rules.extract(HTML, "portal.test")
    assert got is not None
    bare, title, used = got
    assert title == "Parliament passes the Rural Water Act" and used == "div.story-wrap .story-body"
    assert "312 to 140" in bare and "newsletter" not in bare and "Most read" not in bare
    assert rules.extract(HTML, "elsewhere.test") is None
    assert (
        SiteRules.from_config([{**RULE, "content": ["article.nothing"]}]).extract(
            HTML, "portal.test"
        )
        is None
    )


def test_toml_rules(tmp_path: Path) -> None:
    f = tmp_path / "rules.toml"
    f.write_text('[[rule]]\nhost = "portal.test"\ncontent = "#main-text"\nremove = [".related"]\n')
    rule = SiteRules.from_toml(f).for_host("portal.test")
    assert rule is not None and rule.remove == (".related",)
    f.write_text("[[rule")
    with pytest.raises(RuleError):
        SiteRules.from_toml(f)
    with pytest.raises(RuleError):
        SiteRules.from_toml(tmp_path / "missing.toml")


async def page_for(fetcher: HttpFetcher, host: str = "portal.test"):
    import httpx

    raw = RawResponse(
        url=f"https://{host}/s/1", final_url=f"https://{host}/s/1", status=200,
        headers=httpx.Headers({"content-type": "text/html"}), body=HTML.encode(),
        content_type="text/html",
    )  # fmt: skip
    return await fetcher.to_page(raw)


async def test_the_fetcher_uses_the_rule_for_its_host_and_the_general_extractor_elsewhere() -> None:
    plain = await page_for(HttpFetcher())
    ruled = await page_for(HttpFetcher(rules=SiteRules.from_config([RULE])))
    assert (
        "312 to 140" in ruled.markdown and "Subscribe to our daily newsletter" not in ruled.markdown
    )
    assert "Passed lower house" in ruled.markdown and "Most read" not in ruled.markdown
    assert ruled.title == "Parliament passes the Rural Water Act"
    other = await page_for(HttpFetcher(rules=SiteRules.from_config([RULE])), host="other.test")
    assert other.markdown == plain.markdown  # no rule for that host: unchanged behaviour


async def test_a_rule_that_finds_nothing_or_breaks_falls_back() -> None:
    plain = await page_for(HttpFetcher())
    none = await page_for(
        HttpFetcher(rules=SiteRules.from_config([{**RULE, "content": "article.nothing"}]))
    )
    assert none.markdown == plain.markdown
