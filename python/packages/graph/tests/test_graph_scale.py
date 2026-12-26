"""Shortest paths and neighbourhoods on a generated graph of 50,000 edges.

The answers are checked against a plain breadth-first search over the same rows, so a wrong
result fails. How long a query takes is not asserted."""

import uuid
from collections import deque
from datetime import date

import pytest
from graph_support import ORG
from sqlalchemy import text
from tsp.db import scope_org
from tsp.graph import GraphService

N = 10_000  # nodes; each has a ring edge and four chords: 50,000 edges
D = date


def nid(i: int) -> uuid.UUID:
    import hashlib

    return uuid.UUID(hashlib.md5(f"n{i}".encode()).hexdigest())


@pytest.fixture
async def big(db):
    """Node i links to i+1 and to four pseudo-random nodes. Every fifth edge ended in 2023."""
    async with db.session() as s:
        await scope_org(s, ORG)
        await s.execute(
            text(
                "INSERT INTO g_entities (id, org_id, kind, name, attrs, external_ids) "
                "SELECT CAST(md5('n' || i) AS uuid), :org, 'node', 'n' || i, '{}', '{}' "
                "FROM generate_series(0, :n - 1) i"
            ),
            {"org": ORG, "n": N},
        )
        await s.execute(
            text(
                """
                INSERT INTO g_links (id, org_id, src_kind, src_id, rel, dst_kind, dst_id,
                                     valid_from, valid_to, attrs)
                SELECT gen_random_uuid(), :org, 'entity', CAST(md5('n' || i) AS uuid),
                       (ARRAY['cites','amends','partner_of','member_of'])[1 + (i + k) % 4],
                       'entity',
                       CAST(md5('n' || (CASE WHEN k = 0 THEN (i + 1) % :n
                                             ELSE (i * 7919 + k * 104729) % :n END)) AS uuid),
                       DATE '2020-01-01',
                       CASE WHEN (i + k) % 5 = 0 THEN DATE '2023-01-01' END,
                       '{}'
                FROM generate_series(0, :n - 1) i, generate_series(0, 4) k
                WHERE CASE WHEN k = 0 THEN (i + 1) % :n ELSE (i * 7919 + k * 104729) % :n END <> i
                """
            ),
            {"org": ORG, "n": N},
        )
    return db


async def edges(db):
    async with db.session() as s:
        await scope_org(s, ORG)
        rows = await s.execute(text("SELECT src_id, dst_id, rel, valid_to FROM g_links"))
        return [(r.src_id, r.dst_id, r.rel, r.valid_to) for r in rows]


def adjacency(rows, rels=None, at=None):
    adj: dict[uuid.UUID, set[uuid.UUID]] = {}
    for s, d, rel, to in rows:
        if rels and rel not in rels:
            continue
        if at is not None and to is not None and not at < to:
            continue
        adj.setdefault(s, set()).add(d)
        adj.setdefault(d, set()).add(s)
    return adj


def bfs(adj, start, limit):
    dist = {start: 0}
    queue = deque([start])
    while queue:
        x = queue.popleft()
        if dist[x] == limit:
            continue
        for y in adj.get(x, ()):
            if y not in dist:
                dist[y] = dist[x] + 1
                queue.append(y)
    return dist


async def test_generated_graph_has_fifty_thousand_edges(big):
    assert len(await edges(big)) >= 49_990


@pytest.mark.parametrize(
    ("rels", "at"),
    [
        (None, None),
        (("cites", "amends"), None),
        (None, D(2024, 1, 1)),
        (("partner_of",), D(2022, 1, 1)),
    ],
)
async def test_neighbourhood_matches_a_breadth_first_search(big, rels, at):
    rows = await edges(big)
    expect = bfs(adjacency(rows, rels, at), nid(0), 2)
    async with big.session() as s:
        g = GraphService(s)
        found = await g.neighbours(ORG, ("entity", nid(0)), rels=rels, depth=2, at=at)
    reached = {n[1] for e in found for n in (e.src, e.dst)} - {nid(0)}
    assert reached == {k for k in expect if k != nid(0)}
    assert all(e.depth in (1, 2) for e in found)


@pytest.mark.parametrize(
    ("rels", "at"), [(None, None), (("cites", "amends", "partner_of"), D(2024, 1, 1))]
)
async def test_shortest_path_has_the_length_a_breadth_first_search_finds(big, rels, at):
    rows = await edges(big)
    adj = adjacency(rows, rels, at)
    dist = bfs(adj, nid(0), 3)
    targets = [k for k, v in dist.items() if v == 3][:3]
    assert targets, "the generated graph should have nodes three hops away"
    for t in targets:
        async with big.session() as s:
            g = GraphService(s)
            found = await g.paths(
                ORG, ("entity", nid(0)), ("entity", t), max_hops=3, rels=rels, at=at
            )
        assert found and all(len(p.edges) == 3 for p in found)
        for p in found:
            assert p.nodes[0][1] == nid(0) and p.nodes[-1][1] == t
            assert len({n[1] for n in p.nodes}) == len(p.nodes)  # no node twice
            for e in p.edges:
                assert (rels is None or e.rel in rels) and (
                    e.valid_to is None or at is None or at < e.valid_to
                )


async def test_nodes_beyond_the_hop_limit_have_no_path(big):
    rows = await edges(big)
    dist = bfs(adjacency(rows), nid(0), 6)
    far = next(k for k, v in dist.items() if v >= 5)
    async with big.session() as s:
        assert (
            await GraphService(s).paths(ORG, ("entity", nid(0)), ("entity", far), max_hops=3) == []
        )
