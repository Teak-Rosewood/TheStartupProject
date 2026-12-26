from datetime import date

import pytest
from graph_support import ORG, OTHER_ORG
from sqlalchemy import select
from tsp.db import scope_all_orgs
from tsp.graph import SUPERSEDES, Claim, Entity, GraphService, normalise

D = date


def test_normalise_strips_latin_accents_but_keeps_devanagari_marks():
    assert normalise("  Café  MÜLLER ") == "cafe muller"
    assert normalise("दिल्ली") == "दिल्ली"
    assert normalise("") == ""


async def make(g, kind, *names):
    return [await g.upsert_entity(ORG, kind, n) for n in names]


@pytest.fixture
def g(session):
    return GraphService(session, exclusive={"holds_role": "dst"})


# -- entities and resolution ---------------------------------------------------------------------


async def test_upsert_entity_is_idempotent_and_merges(g):
    a = await g.upsert_entity(ORG, "company", "Acme Corp", aliases=["ACME"], attrs={"hq": "Pune"})
    b = await g.upsert_entity(
        ORG, "company", "acme corp", aliases=["Acme Corporation"], attrs={"size": 10}
    )
    assert a.id == b.id and b.attrs == {"hq": "Pune", "size": 10}
    assert {c.entity.id for c in await g.resolve(ORG, "Acme Corporation")} == {a.id}


async def test_upsert_finds_by_external_id_even_when_the_name_changed(g):
    a = await g.upsert_entity(ORG, "company", "Acme", external_ids={"lei": "X1"})
    b = await g.upsert_entity(ORG, "company", "Acme Holdings", external_ids={"lei": "X1"})
    assert a.id == b.id and (await g.resolve(ORG, "Acme Holdings"))[0].entity.id == a.id


async def test_resolve_matches_aliases_in_two_languages(g):
    city = await g.upsert_entity(
        ORG, "place", "Delhi", aliases=[("दिल्ली", "hi"), ("Dilli", "hi"), ("Déli", "es")]
    )
    other = await g.upsert_entity(ORG, "place", "Dehradun")
    hi = await g.resolve(ORG, "दिल्ली", lang="hi")
    es = await g.resolve(ORG, "deli", lang="es")  # accent-insensitive exact match
    assert hi[0].entity.id == city.id and hi[0].how == "exact" and hi[0].score == 1.0
    assert es[0].entity.id == city.id
    assert other.id not in {c.entity.id for c in hi}


async def test_resolve_matches_hindi_and_latin_spellings_of_a_name(g):
    modi = await g.upsert_entity(ORG, "person", "Narendra Modi", aliases=[("नरेंद्र मोदी", "hi")])
    gandhi = await g.upsert_entity(ORG, "person", "राहुल गांधी", lang="hi")
    assert (await g.resolve(ORG, "Narendr Modi"))[0].entity.id == modi.id  # Latin spelling of it
    assert (await g.resolve(ORG, "narendra modi"))[0].how == "exact"
    assert (await g.resolve(ORG, "Rahul Gandhi"))[0].entity.id == gandhi.id
    assert (await g.resolve(ORG, "नरेन्द्र मोदी"))[0].entity.id == modi.id  # spelling variant
    assert (await g.resolve(ORG, "Narender Modi"))[0].entity.id == modi.id  # trigram, Latin only
    assert await g.resolve(ORG, "सोनिया") == []


async def test_alias_csv_round_trips_and_import_is_repeatable(g):
    data = (
        "kind,name,alias,lang\n"
        "person,Narendra Modi,नरेंद्र मोदी,hi\n"
        'person,Narendra Modi,"Modi, N.",en\n'
        "place,Delhi,Dilli,hi\n"
    )
    assert await g.import_aliases(ORG, data) == {"rows": 3, "entities": 2}
    assert await g.import_aliases(ORG, data) == {"rows": 3, "entities": 0}
    assert (await g.resolve(ORG, "modi n"))[0].entity.name == "Narendra Modi"
    out = await g.export_aliases(ORG)
    assert (
        "person,Narendra Modi,नरेंद्र मोदी,hi" in out and 'person,Narendra Modi,"Modi, N.",en' in out
    )
    assert "und-Latn" not in out and "narendr modi" not in out
    assert "Dilli" not in await g.export_aliases(ORG, kind="person")
    assert await g.import_aliases(OTHER_ORG, out) == {"rows": out.count("\n") - 1, "entities": 2}
    assert await g.export_aliases(OTHER_ORG) == out


async def test_alias_csv_import_rejects_bad_files(g):
    with pytest.raises(ValueError, match="columns"):
        await g.import_aliases(ORG, "name,alias\nA,B\n")
    with pytest.raises(ValueError, match="line 2"):
        await g.import_aliases(ORG, "kind,name,alias\nperson,,x\n")


async def test_resolve_falls_back_to_trigram_and_respects_kind_and_org(g):
    prod = await g.upsert_entity(ORG, "product", "Widget Pro Max")
    await g.upsert_entity(ORG, "company", "Widget Pro Max Ltd")
    await g.upsert_entity(OTHER_ORG, "product", "Widget Pro Max")
    got = await g.resolve(ORG, "widget pro maks", kind="product")
    assert [c.entity.id for c in got] == [prod.id] and got[0].how == "trigram" and got[0].score < 1
    assert await g.resolve(ORG, "completely different") == []
    assert await g.resolve(ORG, "   ") == []


async def test_search_entities_is_scoped_to_the_organization(g):
    await g.upsert_entity(ORG, "product", "Blue Widget")
    await g.upsert_entity(OTHER_ORG, "product", "Blue Gadget")
    assert [e.name for e in await g.search_entities(ORG, "blue")] == ["Blue Widget"]
    assert await g.search_entities(ORG, "100%") == []  # LIKE wildcards are literal


# -- links, validity, holders ----------------------------------------------------------------------


async def ceo_fixture(g):
    role = await g.upsert_entity(ORG, "role", "CEO of Acme")
    ann = await g.upsert_entity(ORG, "person", "Ann")
    bo = await g.upsert_entity(ORG, "person", "Bo")
    cy = await g.upsert_entity(ORG, "person", "Cy")
    await g.link(ORG, ann, "holds_role", role, valid_from=D(2018, 1, 1))
    await g.link(ORG, bo, "holds_role", role, valid_from=D(2021, 6, 1))  # closes Ann's link
    await g.link(ORG, cy, "holds_role", role, valid_from=D(2024, 3, 15))  # closes Bo's link
    return role, ann, bo, cy


async def test_holders_is_correct_on_three_dates_across_two_handovers(g):
    role, ann, bo, cy = await ceo_fixture(g)

    async def who(at):
        return [e.name for e in await g.holders(ORG, role, at)]

    assert await who(D(2017, 12, 31)) == []
    assert await who(D(2019, 5, 5)) == ["Ann"]
    assert await who(D(2021, 5, 31)) == ["Ann"]
    assert await who(D(2021, 6, 1)) == [
        "Bo"
    ]  # valid_to is exclusive: the handover day belongs to Bo
    assert await who(D(2024, 3, 14)) == ["Bo"]
    assert await who(D(2030, 1, 1)) == ["Cy"]


async def test_valid_at_before_on_and_after_a_change_date(g):
    role, ann, bo, _ = await ceo_fixture(g)
    before = await g.valid_at(ORG, ann, "holds_role", D(2021, 5, 31))
    on = await g.valid_at(ORG, ann, "holds_role", D(2021, 6, 1))
    after = await g.valid_at(ORG, ann, "holds_role", D(2022, 1, 1))
    assert [e.dst for e in before] == [("entity", role.id)]
    assert on == [] and after == []
    assert before[0].valid_to == D(2021, 6, 1)
    assert [e.src for e in await g.valid_at(ORG, role, "holds_role", D(2021, 6, 1))] == [
        ("entity", bo.id)
    ]


async def test_without_an_exclusive_rel_links_overlap(session):
    g = GraphService(session)  # nothing opted in
    role = await g.upsert_entity(ORG, "role", "Reviewer")
    a, b = await make(g, "person", "A", "B")
    await g.link(ORG, a, "holds_role", role, valid_from=D(2020, 1, 1))
    await g.link(ORG, b, "holds_role", role, valid_from=D(2021, 1, 1))
    assert {e.name for e in await g.holders(ORG, role, D(2022, 1, 1))} == {"A", "B"}


async def test_link_validates_input(g):
    a = await g.upsert_entity(ORG, "x", "a")
    with pytest.raises(ValueError):
        await g.link(ORG, a, "r", a, valid_from=D(2020, 1, 2), valid_to=D(2020, 1, 1))
    with pytest.raises(ValueError):
        await g.link(ORG, ("planet", a.id), "r", a)


async def test_links_of_other_organizations_are_invisible(g):
    role = await g.upsert_entity(ORG, "role", "r")
    p = await g.upsert_entity(ORG, "person", "p")
    await g.link(ORG, p, "holds_role", role, valid_from=D(2020, 1, 1))
    assert await g.holders(OTHER_ORG, role, D(2021, 1, 1)) == []
    assert await g.neighbours(OTHER_ORG, p) == []


# -- neighbours and paths --------------------------------------------------------------------------


async def chain(g, n=5):
    """a0 - a1 - a2 - ... with a back edge a2 -> a0 (a cycle)."""
    ents = [await g.upsert_entity(ORG, "org", f"a{i}") for i in range(n)]
    for x, y in zip(ents, ents[1:], strict=False):
        await g.link(ORG, x, "partner_of", y)
    await g.link(ORG, ents[2], "partner_of", ents[0])
    return ents


async def test_neighbours_by_depth_with_cycles_and_rel_filter(g):
    a = await chain(g)
    d1 = await g.neighbours(ORG, a[0])
    assert {(e.src[1], e.dst[1]) for e in d1} == {(a[0].id, a[1].id), (a[2].id, a[0].id)}
    d3 = await g.neighbours(ORG, a[0], depth=3)
    assert len(d3) == 5 and len({e.id for e in d3}) == 5  # every edge once, despite the cycle
    assert max(e.depth for e in d3) == 3 and d3[0].depth == 1
    assert await g.neighbours(ORG, a[0], rels=["cites"], depth=3) == []


async def test_neighbours_respect_validity_dates(g):
    a, b = await make(g, "org", "a", "b")
    await g.link(ORG, a, "partner_of", b, valid_from=D(2020, 1, 1), valid_to=D(2022, 1, 1))
    assert len(await g.neighbours(ORG, a, at=D(2021, 1, 1))) == 1
    assert await g.neighbours(ORG, a, at=D(2022, 1, 1)) == []
    assert len(await g.neighbours(ORG, a)) == 1  # no date: every edge


async def test_paths_finds_a_three_hop_path_and_stops_at_cycles(g):
    a = await chain(g)
    paths = await g.paths(ORG, a[0], a[3], max_hops=3)
    assert [len(p.edges) for p in paths] == [2, 3]  # via the back edge a0-a2-a3, and a0-a1-a2-a3
    assert paths[1].nodes == [("entity", x.id) for x in a[:4]]
    assert all(len(set(p.nodes)) == len(p.nodes) for p in paths)  # never revisits a node
    assert await g.paths(ORG, a[0], a[4], max_hops=2) == []
    assert (await g.paths(ORG, a[0], a[4], max_hops=3))[0].edges[-1].dst == ("entity", a[4].id)


async def test_paths_between_different_node_kinds(g):
    e = await g.upsert_entity(ORG, "org", "acme")
    doc = await g.add_document(ORG, title="Press release")
    claim = await g.add_claim(ORG, e.id, "announced", "Acme announced X", document_id=doc.id)
    await g.link(ORG, claim, "extracted_from", doc)
    await g.link(ORG, e, "subject_of", claim)
    (path,) = await g.paths(ORG, e, doc, max_hops=2)
    assert [k for k, _ in path.nodes] == ["entity", "claim", "document"]


async def test_chain_follows_citations_one_way_with_depth_and_cycle_guard(g):
    a, b, c, d = [await g.add_document(ORG, title=n) for n in "ABCD"]
    await g.link(ORG, a, "cites", b)
    await g.link(ORG, b, "amends", c)
    await g.link(ORG, c, "cites", d)
    await g.link(ORG, d, "cites", a)  # a cycle
    await g.link(ORG, a, "mentions", d)  # not a citation relation
    out = await g.chain(ORG, a)
    assert [(e.rel, e.depth, e.dst[1]) for e in out] == [
        ("cites", 1, b.id),
        ("amends", 2, c.id),
        ("cites", 3, d.id),
    ]
    assert [e.depth for e in await g.chain(ORG, a, max_depth=2)] == [1, 2]
    back = await g.chain(ORG, c, direction="in")
    assert [(e.src[1], e.depth) for e in back] == [(b.id, 1), (a.id, 2), (d.id, 3)]
    assert [e.rel for e in await g.chain(ORG, a, rels=["mentions"])] == ["mentions"]
    assert await g.chain(OTHER_ORG, a) == []
    with pytest.raises(ValueError):
        await g.chain(ORG, a, direction="sideways")


async def test_chain_respects_validity_dates(g):
    a, b = [await g.add_document(ORG, title=n) for n in "AB"]
    await g.link(ORG, a, "cites", b, valid_from=D(2020, 1, 1), valid_to=D(2022, 1, 1))
    assert len(await g.chain(ORG, a, at=D(2021, 1, 1))) == 1
    assert await g.chain(ORG, a, at=D(2022, 1, 1)) == []


# -- claims and stances ----------------------------------------------------------------------------


async def test_claims_keep_provenance_and_reject_ambiguous_objects(g, session):
    p = await g.upsert_entity(ORG, "product", "Widget")
    doc = await g.add_document(ORG, title="Review", kind="review", lang="en")
    claim = await g.add_claim(
        ORG, p.id, "battery_life_hours", "Battery lasts 12 hours", object_value=12,
        document_id=doc.id, quote=(10, 31), confidence=0.8, extracted_by="m@v3",
    )  # fmt: skip
    got = (await session.execute(select(Claim).where(Claim.id == claim.id))).scalar_one()
    assert (got.quote_start, got.quote_end, got.status, got.object_value) == (10, 31, "auto", 12)
    with pytest.raises(ValueError):
        await g.add_claim(ORG, p.id, "x", "x", object_id=p.id, object_value=1)


async def test_stances_return_each_holders_latest_as_of_a_date(g):
    a, b = await make(g, "person", "A", "B")
    await g.set_stance(ORG, a.id, "pricing", -0.5, D(2020, 1, 1))
    await g.set_stance(ORG, a.id, "pricing", 0.5, D(2022, 1, 1))
    await g.set_stance(ORG, b.id, "pricing", 1.0, D(2021, 1, 1))
    now = {s.holder_id: float(s.position) for s in await g.stances(ORG, "pricing")}
    then = {s.holder_id: float(s.position) for s in await g.stances(ORG, "pricing", D(2021, 6, 1))}
    assert now == {a.id: 0.5, b.id: 1.0} and then == {a.id: -0.5, b.id: 1.0}


async def test_delete_org_removes_only_that_org(g, session):
    await ceo_fixture(g)
    other = await g.upsert_entity(OTHER_ORG, "x", "keep")
    await g.delete_org(ORG)
    await scope_all_orgs(session)  # look across organizations, as maintenance code would
    left = (await session.execute(select(Entity))).scalars().all()
    assert [e.id for e in left] == [other.id]


async def test_a_newer_document_supersedes_an_older_one_over_time(g):
    v1 = await g.add_document(ORG, title="Policy v1", published_at=D(2024, 1, 1))
    v2 = await g.add_document(ORG, title="Policy v2", published_at=D(2025, 1, 1))
    v3 = await g.add_document(ORG, title="Policy v3")
    link = await g.supersede(ORG, v1, v2)
    assert (link.src_id, link.rel, link.dst_id, link.valid_from) == (
        v2.id,
        SUPERSEDES,
        v1.id,
        D(2025, 1, 1),
    )  # starts when the new version was published
    await g.supersede(ORG, v2.id, v3.id, on=D(2026, 3, 1))

    assert (await g.current(ORG, v1, at=D(2024, 6, 1))).id == v1.id
    assert (await g.current(ORG, v1, at=D(2025, 6, 1))).id == v2.id
    assert (await g.current(ORG, v1, at=D(2026, 6, 1))).id == v3.id
    assert (await g.current(ORG, v3, at=D(2026, 6, 1))).id == v3.id
    assert [d.title for d in await g.versions(ORG, v2, at=D(2026, 6, 1))] == [
        "Policy v1",
        "Policy v2",
        "Policy v3",
    ]
    assert [d.title for d in await g.versions(ORG, v2, at=D(2025, 6, 1))] == [
        "Policy v1",
        "Policy v2",
    ]


async def test_superseding_again_closes_the_earlier_successor(g):
    old = await g.add_document(ORG, title="Draft")
    a = await g.add_document(ORG, title="Take A")
    b = await g.add_document(ORG, title="Take B")
    first = await g.supersede(ORG, old, a, on=D(2025, 1, 1))
    await g.supersede(ORG, old, b, on=D(2025, 2, 1))
    await g.s.refresh(first)  # the end date was set by an update, not on this object
    assert first.valid_to == D(2025, 2, 1)
    assert (await g.current(ORG, old, at=D(2025, 1, 15))).id == a.id
    assert (await g.current(ORG, old, at=D(2025, 3, 1))).id == b.id


async def test_supersede_refuses_loops_itself_and_other_organizations(g):
    a = await g.add_document(ORG, title="A")
    b = await g.add_document(ORG, title="B")
    c = await g.add_document(ORG, title="C")
    await g.supersede(ORG, a, b, on=D(2025, 1, 1))
    await g.supersede(ORG, b, c, on=D(2025, 2, 1))
    with pytest.raises(ValueError, match="loop"):
        await g.supersede(ORG, c, a, on=D(2025, 3, 1))
    with pytest.raises(ValueError, match="itself"):
        await g.supersede(ORG, a, a)
    elsewhere = await g.add_document(OTHER_ORG, title="Other")
    with pytest.raises(LookupError):
        await g.supersede(ORG, a, elsewhere.id)
    with pytest.raises(LookupError):
        await g.current(OTHER_ORG, a)


async def test_backfilling_an_earlier_holder_does_not_leave_two(g):
    role = await g.upsert_entity(ORG, "role", "Speaker")
    ann, bo, cy = await make(g, "person", "Ann", "Bo", "Cy")
    await g.link(ORG, bo, "holds_role", role, valid_from=D(2022, 1, 1))
    await g.link(ORG, ann, "holds_role", role, valid_from=D(2018, 1, 1))
    await g.link(ORG, cy, "holds_role", role, valid_from=D(2020, 1, 1))

    async def who(at):
        return [e.name for e in await g.holders(ORG, role, at)]

    assert [await who(D(y, 6, 1)) for y in (2019, 2021, 2023)] == [["Ann"], ["Cy"], ["Bo"]]


async def test_a_second_holder_from_the_same_day_replaces_the_first(g):
    role = await g.upsert_entity(ORG, "role", "Chair")
    ann, bo = await make(g, "person", "Ann", "Bo")
    await g.link(ORG, ann, "holds_role", role, valid_from=D(2020, 1, 1))
    await g.link(ORG, bo, "holds_role", role, valid_from=D(2020, 1, 1))
    assert [e.name for e in await g.holders(ORG, role, D(2021, 1, 1))] == ["Bo"]


async def test_namesakes_with_different_external_ids_stay_apart(g):
    first = await g.upsert_entity(ORG, "person", "Ram Kumar", external_ids={"mp": "1"})
    second = await g.upsert_entity(ORG, "person", "Ram Kumar", external_ids={"mp": "2"})
    assert first.id != second.id and first.external_ids == {"mp": "1"}
    again = await g.upsert_entity(ORG, "person", "Ram Kumar", external_ids={"mp": "2"})
    assert again.id == second.id
    third = await g.upsert_entity(ORG, "person", "Ram Kumar", external_ids={"mp": "3"})
    assert third.id not in (first.id, second.id)


async def test_resolve_ranks_the_asked_language_first(g):
    await g.upsert_entity(ORG, "paper", "Daily One", aliases=[("Samachar", "en")])
    hindi = await g.upsert_entity(ORG, "paper", "Daily Two", aliases=[("Samachar", "hi")])
    assert (await g.resolve(ORG, "Samachar", lang="hi"))[0].entity.id == hindi.id


# -- export --------------------------------------------------------------------------------------


async def test_export_jsonld_and_graphml_with_caps(g):
    from xml.etree import ElementTree

    from tsp.graph import export_subgraph, to_graphml, to_jsonld

    a = await chain(g)
    odd = await g.upsert_entity(ORG, "org", "R&D <Labs>")
    await g.link(ORG, a[0], "partner_of", odd, valid_from=D(2020, 1, 1))
    sub = await export_subgraph(g, ORG, a[0], depth=2)
    assert not sub.truncated
    ids = {n.id for n in sub.nodes}
    assert str(odd.id) in ids and str(a[2].id) in ids and str(a[4].id) not in ids
    assert all(str(e.src[1]) in ids and str(e.dst[1]) in ids for e in sub.edges)

    import json

    doc = json.loads(to_jsonld(sub))
    graph = {n["@id"]: n for n in doc["@graph"]}
    root = graph[f"urn:tsp:entity:{a[0].id}"]
    assert any(x["validFrom"] == "2020-01-01" for x in root["partner_of"] if "validFrom" in x)

    xml = ElementTree.fromstring(to_graphml(sub))  # escaped, so it parses
    labels = {
        d.text
        for d in xml.iter("{http://graphml.graphdrawing.org/xmlns}data")
        if d.get("key") == "label"
    }
    assert "R&D <Labs>" in labels

    small = await export_subgraph(g, ORG, a[0], depth=2, max_nodes=2)
    assert small.truncated and len(small.nodes) <= 2
    nodes = {n.id for n in small.nodes}
    assert all(str(e.src[1]) in nodes and str(e.dst[1]) in nodes for e in small.edges)
    capped = await export_subgraph(g, ORG, a[0], depth=2, max_edges=1)
    assert capped.truncated and len(capped.edges) == 1


# -- duplicate candidates ------------------------------------------------------------------------


async def test_duplicate_candidates_rank_pairs_and_skip_namesakes(g):
    from tsp.graph import duplicate_candidates
    from tsp.graph.duplicates import to_csv

    a1 = await g.upsert_entity(ORG, "org", "Acme Corporation")
    a2 = await g.upsert_entity(ORG, "org", "Acme Corporations")  # a typo: a similar name
    b1 = await g.upsert_entity(ORG, "org", "Globex", external_ids={"lei": "L1"})
    b2 = await g.upsert_entity(ORG, "org", "Globex Intl", external_ids={"lei": "L2"})  # other id
    c1 = await g.upsert_entity(ORG, "org", "Initech", external_ids={"gst": "G9"})
    c2 = Entity(org_id=ORG, kind="org", name="Initech Software", external_ids={"gst": "G9"})
    g.s.add(c2)  # upsert would have matched the id, so a loaded duplicate is added directly
    await g.s.flush()
    await g.add_aliases(ORG, c2.id, ["Initech Software"])
    p = await g.upsert_entity(ORG, "person", "Acme Corporation")  # same name, other kind
    other = await OTHER_ORG_ENTITY(g)

    found = await duplicate_candidates(g, ORG)
    pairs = {frozenset((c.a.id, c.b.id)): c for c in found}
    assert frozenset((a1.id, a2.id)) in pairs
    assert pairs[frozenset((a1.id, a2.id))].reason == "similar names"
    assert pairs[frozenset((c1.id, c2.id))].reason == "external id"
    assert pairs[frozenset((c1.id, c2.id))].score == 1.0
    assert frozenset((b1.id, b2.id)) not in pairs  # different lei: namesakes
    assert all(p.id not in (c.a.id, c.b.id) for c in found)  # kinds are never mixed
    assert all(other.id not in (c.a.id, c.b.id) for c in found)  # nor organizations
    assert [c.score for c in found] == sorted((c.score for c in found), reverse=True)

    only_person = await duplicate_candidates(g, ORG, "person")
    assert only_person == []
    strict = await duplicate_candidates(g, ORG, min_score=0.99)
    assert frozenset((a1.id, a2.id)) not in {frozenset((c.a.id, c.b.id)) for c in strict}
    assert len(await duplicate_candidates(g, ORG, limit=1)) == 1

    rows = to_csv(found).splitlines()
    assert rows[0] == "kind,score,reason,a_id,a_name,b_id,b_name" and len(rows) == len(found) + 1
    with pytest.raises(ValueError):
        await duplicate_candidates(g, ORG, min_score=0.1)


async def OTHER_ORG_ENTITY(g):
    return await g.upsert_entity(OTHER_ORG, "org", "Acme Corporations")


# -- link provenance -----------------------------------------------------------------------------


async def test_link_provenance_is_stored_read_and_queried_by_confidence(g):
    from tsp.graph import Provenance, low_confidence_links
    from tsp.graph.provenance import read

    a, b, c = await make(g, "org", "A", "B", "C")
    doc = await g.add_document(ORG, title="Act")
    sure = await g.link(ORG, a, "cites", b, provenance=Provenance(doc.id, "ner 1.4", 0.95))
    unsure = await g.link(ORG, a, "amends", c, provenance=Provenance(doc.id, "ner 1.4", 0.4))
    plain = await g.link(ORG, b, "cites", c, attrs={"note": "kept"})

    p = read(unsure.attrs)
    assert (p.source_document_id, p.extractor, p.confidence) == (doc.id, "ner 1.4", 0.4)
    assert read(plain.attrs) is None and plain.attrs == {"note": "kept"}

    low = await low_confidence_links(g, ORG, 0.6)
    assert [e.id for e in low] == [unsure.id]
    assert [e.id for e in await low_confidence_links(g, ORG, 0.99)] == [unsure.id, sure.id]
    both = await low_confidence_links(g, ORG, 0.6, include_unrated=True)
    assert [e.id for e in both] == [unsure.id, plain.id]
    assert await low_confidence_links(g, ORG, 0.6, rel="cites") == []
    assert await low_confidence_links(g, OTHER_ORG, 0.99) == []
    assert read((await g.neighbours(ORG, a, rels=["amends"]))[0].attrs).confidence == 0.4


async def test_provenance_is_validated_and_can_be_required(g, session):
    from tsp.graph import GraphService, Provenance

    a, b = await make(g, "org", "A", "B")
    other_doc = await g.add_document(OTHER_ORG, title="Elsewhere")
    with pytest.raises(ValueError, match="between 0 and 1"):
        await g.link(ORG, a, "cites", b, provenance=Provenance(None, "x", 1.5))
    with pytest.raises(ValueError, match="not in this organization"):
        await g.link(ORG, a, "cites", b, provenance=Provenance(other_doc.id, "x", 0.5))
    strict = GraphService(session, require_provenance=True)
    with pytest.raises(ValueError, match="needs source document"):
        await strict.link(ORG, a, "cites", b)
    doc = await g.add_document(ORG, title="Act")
    await strict.link(ORG, a, "cites", b, provenance=Provenance(doc.id, "ner 1", 0.8))
