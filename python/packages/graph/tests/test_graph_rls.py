from datetime import date

from graph_support import ORG, OTHER_ORG
from sqlalchemy import text
from tsp.db import scope_all_orgs, scope_org
from tsp.graph import GraphService, SeriesService, enrich_on_demand

TABLES = (
    "g_entities", "g_aliases", "g_documents", "g_claims", "g_links", "g_stances", "g_series",
    "g_observations", "g_enrichments",
)  # fmt: skip


class Tag:
    name, version = "tag", "1"

    async def run(self, ctx, target) -> None:
        await ctx.graph.add_claim(ctx.org_id, target[1], "tagged", "yes", object_value="yes")


async def fill(session, org: str) -> None:
    g = GraphService(session)
    a = await g.upsert_entity(org, "product", "Widget", aliases=["WidgetPro"])
    b = await g.upsert_entity(org, "company", "Acme")
    doc = await g.add_document(org, source_ref=f"{org}/review", title="Review")
    await g.add_claim(org, a.id, "rated", "Good", object_value="4", document_id=doc.id)
    await g.link(org, b, "makes", a, valid_from=date(2020, 1, 1))
    await g.set_stance(org, b.id, "price", 0.5, date(2021, 1, 1))
    sv = SeriesService(session)
    s = await sv.upsert_series(org, "price", "Price")
    await sv.add_observations(org, s.id, [{"period_start": date(2020, 1, 1), "value": 5}])
    assert await enrich_on_demand(session, org, ("entity", a.id), Tag())


async def counts(session) -> dict[str, int]:
    return {
        t: (await session.execute(text(f"SELECT count(*) FROM {t}"))).scalar_one() for t in TABLES
    }


async def test_each_organization_sees_only_its_own_graph(db):
    async with db.session() as s:
        await fill(s, ORG)
        await fill(s, OTHER_ORG)  # one transaction, moving between organizations
        await s.commit()

    async with db.session() as s:  # no scope: nothing
        assert set((await counts(s)).values()) == {0}
    async with db.session() as s:
        await scope_org(s, ORG)
        mine = await counts(s)
        assert all(n > 0 for n in mine.values()), mine
        await scope_all_orgs(s)
        assert await counts(s) == {t: 2 * n for t, n in mine.items()}

    async with db.session() as s:
        g = GraphService(s)
        widget = (await g.resolve(ORG, "widget"))[0].entity
        # the other organization's rows stay out even by id, and writes into it are refused
        assert await g.neighbours(OTHER_ORG, ("entity", widget.id)) == []
        await scope_org(s, OTHER_ORG)
        refused = False
        try:
            async with s.begin_nested():
                await s.execute(
                    text("INSERT INTO g_entities (org_id, kind, name) VALUES (:o, 'x', 'y')"),
                    {"o": ORG},
                )
        except Exception:
            refused = True
        assert refused

    async with db.session() as s:
        await GraphService(s).delete_org(ORG)
        await s.commit()
    async with db.session() as s:
        await scope_all_orgs(s)
        assert await counts(s) == mine  # only the other organization is left
