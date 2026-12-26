"""Snapshots of every built-in template's subject and plain text, plus partials and text overrides.

Run with ``UPDATE_SNAPSHOTS=1`` to rewrite the snapshots after an intended change."""

import os
from pathlib import Path

import pytest
from test_notify import PEOPLE
from tsp.notify import Templates

HERE = Path(__file__).parent
SNAP = HERE / "snapshots"
BASE = {
    "brand": "Acme",
    "footer": "Acme Pvt Ltd, Bengaluru",
    "unsubscribe_url": "https://x.test/u?t=1",
}


@pytest.mark.parametrize("name", sorted(PEOPLE))
def test_built_in_templates_match_their_snapshots(name):
    r = Templates().render(name, {**BASE, **PEOPLE[name]})
    got = f"Subject: {r.subject}\n\n{r.text}"
    path = SNAP / f"{name}.txt"
    if os.environ.get("UPDATE_SNAPSHOTS"):
        path.write_text(got)
    assert path.exists(), f"no snapshot for {name}: run with UPDATE_SNAPSHOTS=1"
    assert got == path.read_text()


def test_partials_render_in_html_and_read_well_as_text():
    t = Templates(HERE / "templates")
    r = t.render(
        "order_shipped",
        {
            **BASE,
            "name": "Asha",
            "order": "A-17",
            "carrier": "Bluedart",
            "items": ["Kettle", "Mug & saucer"],
            "track_url": "https://track.test/a17",
        },
    )
    assert r.subject == "Your order A-17 has shipped"
    assert 'href="https://track.test/a17"' in r.html and "Mug &amp; saucer" in r.html
    assert "Order: A-17" in r.text and "Carrier: Bluedart" in r.text
    assert "- Kettle\n- Mug & saucer" in r.text
    assert "Track your parcel (https://track.test/a17)" in r.text and "<" not in r.text


def test_a_txt_template_replaces_the_derived_plain_text():
    t = Templates(HERE / "templates")
    r = t.render("order_shipped_plain", {**BASE, "order": "A-1", "track_url": "https://t.test/1"})
    assert r.text == "Order A-1 & friends\n\nTrack it: https://t.test/1\n"  # not escaped
    assert "awkward" in r.html


def test_the_txt_override_has_strict_variables_too():
    with pytest.raises(Exception, match="undefined"):
        Templates(HERE / "templates").render("order_shipped_plain", {**BASE, "order": "A-1"})
