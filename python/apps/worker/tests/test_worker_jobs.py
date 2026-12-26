import dataclasses
import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from tsp.audit import Actor
from tsp.cms import CmsService
from tsp.db import scope_org
from tsp.graph import Document, Entity, GraphService, SeriesService
from tsp.jobs import JobContext, JobRegistry, Worker
from tsp.notify.models import EmailPreference
from tsp.sources import Source
from tsp.sources.models import Item as SourceItem
from tsp.trends import CandidateRow
from tsp_worker.cli import read_topics, sample_file, seed
from tsp_worker.composition import build_registry
from tsp_worker.knowledge import ingest_source_items, series_key
from tsp_worker.settings import Settings
from worker_support import ORG

ANN, BO = Actor("ann", "editor"), Actor("bo", "reviewer")
BODY = [{"type": "paragraph", "text": "Simmer gently."}]

LIBRARY_JOBS = {
    "sources.sync",
    "sources.check",
    "sources.reconcile",
    "sources.dispatch",
    "trends.collect",
    "trends.scan",
    "trends.prune",
    "trends.weekly_report",
    "graph.ingest",
    "distribute.site",
    "distribute.cards",
    "distribute.digest",
    "i18n.report",
}


async def run(registry: JobRegistry, db, name: str, payload: dict | None = None) -> None:
    async with db.session() as s:
        await registry.handlers[name](JobContext(s, 1, 1, name, database=db), payload or {})


async def seeded(parts) -> JobRegistry:
    await seed(parts.settings, parts.db, sample_file("sources.csv"), sample_file("topics.csv"))
    return build_registry(parts)


# -- wiring --------------------------------------------------------------------------------------


async def test_every_library_has_jobs_and_every_job_runs_on_a_schedule_or_is_dispatched(parts):
    reg = build_registry(parts)
    assert LIBRARY_JOBS | {"notify.send_email"} == set(reg.handlers)
    scheduled = {job for _, job, _ in reg.schedules.values()}
    # sync is queued by dispatch, email delivery by whoever queues a message
    assert set(reg.handlers) - scheduled == {"sources.sync", "notify.send_email"}


def test_settings_from_env():
    s = Settings.from_env(
        {
            "DATABASE_URL": "postgresql://x/y",
            "WORKER_ORG_ID": "acme",
            "SITE_URL": "https://acme.test/",
            "SITE_LANGUAGES": "hi, en",
            "WORKER_SOURCES": "a,b",
            "TRENDS_FEEDS": "https://f.test/rss",
            "TRENDS_GDELT": "1",
            "PAYWALLED_TYPES": "analysis",
            "DIGEST_WEEKDAY": "4",
            "SITEMAP_PAGE_SIZE": "1000",
        }
    )
    assert s.sitemap_page_size == 1000 and Settings.from_env({}).sitemap_page_size == 50_000
    assert (s.org_id, s.site_url, s.languages, s.default_lang) == (
        "acme",
        "https://acme.test",
        ("hi", "en"),
        "hi",
    )
    assert (s.source_keys, s.trend_feeds, s.gdelt, s.paywalled_types, s.digest_weekday) == (
        ("a", "b"),
        ("https://f.test/rss",),
        True,
        ("analysis",),
        4,
    )
    assert Settings.from_env({}).gdelt is False


def test_signals_need_no_network_unless_asked(settings):
    from tsp_worker.composition import signals

    assert set(signals(settings)) == {"source:recipes-sample"}
    more = Settings(trend_feeds=("https://f.test/rss",), gdelt=True)
    assert set(signals(more)) == {
        "source:recipes-sample",
        "feed_volume",
        "emerging_terms",
        "gdelt_volume",
    }


def test_sample_topics_file():
    topics = read_topics(sample_file("topics.csv"))
    assert [t["key"] for t in topics] == ["soup", "baking", "citrus"]
    assert topics[0]["keywords"] == ["soup", "broth", "stew"]


def test_jobs_command_lists_schedules(capsys, monkeypatch, tmp_path):
    from tsp_worker.cli import main

    monkeypatch.setenv("TSP_WORKER_DIR", str(tmp_path))
    assert main(["jobs"]) == 0
    out = capsys.readouterr().out
    assert "graph.ingest               every 15m" in out
    assert "sources.sync               on demand" in out


# -- sources -> graph ------------------------------------------------------------------------------


async def test_fetched_recipes_become_graph_entities_linked_to_topics(parts, db, owner, site):
    reg = await seeded(parts)
    await run(reg, db, "sources.sync", {"source_key": "recipes-sample"})
    assert set(site.hosts) == {"recipes.example.com"}  # the invented site, served by the fixture

    await run(reg, db, "graph.ingest")
    async with db.session() as s:
        await scope_org(s, ORG)  # the graph is protected per organization
        g = GraphService(s)
        recipes = {
            e.name: e
            for e in (
                await s.execute(select(Entity).where(Entity.org_id == ORG, Entity.kind == "recipe"))
            ).scalars()
        }
        assert set(recipes) == {"Tomato soup", "Lemon cake", "Flat bread"}
        about = {}
        for name, e in recipes.items():
            edges = await g.neighbours(ORG, e, rels=["about"])
            topics = [await s.get(Entity, edge.dst[1]) for edge in edges]
            about[name] = sorted(t.name for t in topics)
        assert about == {
            "Tomato soup": ["Soups"],
            "Lemon cake": ["Baking", "Citrus"],
            "Flat bread": ["Baking"],
        }
        docs = (await s.execute(select(Document).where(Document.org_id == ORG))).scalars().all()
        assert len(docs) == 3 and {d.kind for d in docs} == {"recipes-sample/recipes"}
        topics = (
            (await s.execute(select(Entity).where(Entity.org_id == ORG, Entity.kind == "topic")))
            .scalars()
            .all()
        )
        assert len(topics) == 3  # one entity per topic, shared by every recipe about it

    # Nothing new: a second run writes nothing.
    async with db.session() as s:
        r = await ingest_source_items(s, ORG, ["recipes-sample"])
    assert (r.new, r.updated) == (0, 0)

    # The site changed one recipe: its document follows, without new links.
    async with owner.session() as s:
        await s.execute(text("UPDATE src_items SET checksum = 'changed' WHERE external_id = '101'"))
    async with db.session() as s:
        r = await ingest_source_items(s, ORG, ["recipes-sample"])
        links = (await s.execute(text("SELECT count(*) FROM g_links"))).scalar_one()
    assert (r.new, r.updated) == (0, 1)
    assert links == 3 + 4  # described_in per recipe, plus four "about" links


async def test_ingest_ignores_sources_it_was_not_given(parts, db, owner):
    await seeded(parts)
    async with owner.session() as s:
        other = Source(key="elsewhere", name="E", url="https://e.test", strategies=["scrape"])
        s.add(other)
        await s.flush()
        s.add(
            SourceItem(
                source_id=other.id,
                stream="recipes",
                external_id="1",
                checksum="x",
                meta={"title": "Pea soup"},
            )
        )
    async with db.session() as s:
        r = await ingest_source_items(s, ORG, ["recipes-sample"])
    assert r.new == 0


# -- sources -> trends -> graph series --------------------------------------------------------------


async def test_a_spike_in_fetched_items_becomes_a_candidate_and_a_graph_series(parts, db, owner):
    reg = await seeded(parts)
    now = datetime.now(UTC)
    yesterday = (now - timedelta(days=1)).date()
    noon = datetime.combine(yesterday, datetime.min.time(), tzinfo=UTC) + timedelta(hours=12)
    async with owner.session() as s:
        source = (
            await s.execute(select(Source).where(Source.key == "recipes-sample"))
        ).scalar_one()
        rows = [(noon - timedelta(days=d), f"Soup of day {d}") for d in range(1, 15)]  # steady
        rows += [(noon + timedelta(minutes=m), f"Winter soup {m}") for m in range(9)]  # spike
        for n, (at, title) in enumerate(rows):
            s.add(
                SourceItem(
                    source_id=source.id,
                    stream="recipes",
                    external_id=f"t{n}",
                    checksum=str(n),
                    fetched_at=at,
                    meta={"title": title},
                )
            )

    await run(reg, db, "trends.collect")
    await run(reg, db, "trends.scan")

    async with owner.session() as s:
        cands = (
            (await s.execute(select(CandidateRow).where(CandidateRow.day == yesterday)))
            .scalars()
            .all()
        )
        assert [c.label for c in cands] == ["Soups"]
        obs = await SeriesService(s).get(ORG, series_key("soup"))
    assert [o.period_start for o in obs] == [yesterday]
    assert float(obs[0].value) == pytest.approx(float(cands[0].score))
    assert obs[0].attrs["components"] == cands[0].components

    # Scanning the same day again does not record the score twice.
    await run(reg, db, "trends.scan")
    async with db.session() as s:
        assert len(await SeriesService(s).get(ORG, series_key("soup"))) == 1


def test_series_keys():
    assert series_key("soup") == "trends.soup"
    assert series_key("soup", "IN") == "trends.soup.in"


# -- CMS -> distribute and i18n -------------------------------------------------------------------


async def publish(s, slug: str, title: str, *, hindi: str | None = None, type: str = "recipe"):
    cms = CmsService(s)
    item = await cms.create(ORG, type, slug, "ann")
    await cms.save_version(
        ORG, item.id, "en", title=title, summary=f"{title}, step by step.", body=BODY
    )
    if hindi:
        await cms.save_version(ORG, item.id, "hi", title=hindi, body=BODY)
        await cms.mark_variant_ready(ORG, item.id, "hi")
    await cms.submit(ORG, item.id, ANN)
    await cms.approve(ORG, item.id, BO)
    return await cms.publish(ORG, item.id, BO)


async def test_site_files_list_every_published_language(parts, db, files):
    reg = build_registry(parts)
    async with db.session() as s:
        await publish(s, "dal", "Yellow dal", hindi="पीली दाल")
        await publish(s, "toast", "Toast")
        draft = await CmsService(s).create(ORG, "recipe", "draft", "ann")
        await CmsService(s).save_version(ORG, draft.id, "en", title="Not yet", body=BODY)

    await run(reg, db, "distribute.site")
    en = (await files.get("site/sitemap-en.xml")).decode()
    hi = (await files.get("site/sitemap-hi.xml")).decode()
    assert "https://site.test/en/dal" in en and "https://site.test/en/toast" in en
    assert "/hi/dal" in hi and "toast" not in hi
    assert "draft" not in en
    assert 'hreflang="hi"' in en  # the English page points at its translation
    index = (await files.get("site/sitemap.xml")).decode()
    assert "https://site.test/sitemap-hi.xml" in index
    robots = (await files.get("site/robots.txt")).decode()
    assert "Sitemap: https://site.test/sitemap.xml" in robots
    news = (await files.get("site/sitemap-news.xml")).decode()
    assert "Sample Kitchen" in news and "/en/toast" in news


async def test_a_long_language_list_is_split_into_sitemap_pages_with_x_default(parts, db, files):
    import dataclasses

    parts.site.settings = dataclasses.replace(parts.site.settings, sitemap_page_size=2)
    async with db.session() as s:
        for slug in ("a", "b", "c"):
            await publish(s, slug, slug.upper(), hindi="हिन्दी" if slug == "a" else None)
    async with db.session() as s:
        counts = await parts.site.publish_files(s)
    assert counts["sitemap-en.xml"] == 2 and counts["sitemap-en-2.xml"] == 1
    assert "sitemap-hi-2.xml" not in counts  # one Hindi story: one file
    index = (await files.get("site/sitemap.xml")).decode()
    assert "https://site.test/sitemap-en-2.xml" in index and "sitemap-hi-2" not in index
    one = (await files.get("site/sitemap-en.xml")).decode()
    two = (await files.get("site/sitemap-en-2.xml")).decode()
    assert one.count("<url>") == 2 and two.count("<url>") == 1
    assert 'hreflang="x-default" href="https://site.test/en/' in one
    assert counts["sitemap.xml"] == 2 + 1 + 1  # two English pages, one Hindi, the news sitemap


async def test_a_corrected_story_keeps_its_date_and_says_when_it_changed(parts, db, files):
    from tsp_worker.content import published_items

    async with db.session() as s:
        item = await publish(s, "toast", "Toast")
    first = item.published_at
    async with db.session() as s:
        await scope_org(s, ORG)
        (before,) = await published_items(s, ORG)
    assert before.updated_at is None
    async with db.session() as s:
        await scope_org(s, ORG)
        cms = CmsService(s)
        await cms.save_version(ORG, item.id, "en", title="Toast, fixed", body=BODY)
        await cms.submit(ORG, item.id, ANN)
        await cms.approve(ORG, item.id, BO)
        await cms.publish(ORG, item.id, BO, kind="correction", public_note="Fixed the time.")
    async with db.session() as s:
        (after,) = await published_items(s, ORG)
    assert after.published_at == first and after.updated_at is not None
    assert after.updated_at > first


async def test_sitemaps_keep_every_story_not_just_the_newest(parts, db, files):
    async with db.session() as s:
        await publish(s, "toast", "Toast")
        await scope_org(s, ORG)
        # an archive bigger than one query's worth of parameters, written straight to the tables
        await s.execute(
            text(
                "INSERT INTO cms_items (id, org_id, type, slug, primary_lang, state, published_at)"
                " SELECT gen_random_uuid(), :o, 'recipe', 'old-' || n, 'en', 'published',"
                " now() - interval '30 days' FROM generate_series(1, 33000) n"
            ),
            {"o": ORG},
        )
        await s.execute(
            text(
                "INSERT INTO cms_versions (id, item_id, number, lang, title, summary, body,"
                " created_at) SELECT gen_random_uuid(), id, 1, 'en', slug, '', '[]'::jsonb,"
                " published_at FROM cms_items WHERE slug LIKE 'old-%'"
            )
        )
        await s.execute(
            text(
                "UPDATE cms_items i SET published_version_id = v.id, current_version_id = v.id"
                " FROM cms_versions v WHERE v.item_id = i.id AND i.slug LIKE 'old-%'"
            )
        )
    async with db.session() as s:
        counts = await parts.site.publish_files(s)
    assert counts["sitemap-en.xml"] == 33001
    assert (await files.get("site/sitemap-en.xml")).count(b"<url>") == 33001


async def test_share_cards_are_drawn_once_per_item_and_language(parts, db, files):
    reg = build_registry(parts)
    async with db.session() as s:
        await publish(s, "toast", "Toast")
        await publish(s, "tea", "Ginger tea")
    async with db.session() as s:
        run1 = await parts.site.render_cards(s)
        run2 = await parts.site.render_cards(s)
    assert (run1.rendered, run1.failed) == (2, [])
    assert (run2.rendered, run2.existing) == (0, 2)
    keys = sorted(p.relative_to(files.dir).as_posix() for p in files.dir.rglob("*.png"))
    assert len(keys) == 2 and all(k.startswith("cards/") for k in keys)
    assert (await files.get(keys[0]))[:8] == b"\x89PNG\r\n\x1a\n"
    await run(reg, db, "distribute.cards")  # the job is the same call


async def test_cards_respect_the_per_run_limit(parts, db):
    async with db.session() as s:
        for n in range(3):
            await publish(s, f"r{n}", f"Recipe {n}")
    async with db.session() as s:
        assert (await parts.site.render_cards(s, limit=2)).rendered == 2
        assert (await parts.site.render_cards(s, limit=2)).rendered == 1


async def test_weekly_digest_goes_to_opted_in_addresses_on_its_day(parts, db, outbox):
    other_day = (datetime.now(UTC).weekday() + 1) % 7
    parts.settings = dataclasses.replace(parts.settings, digest_weekday=other_day)
    reg = build_registry(parts)
    async with db.session() as s:
        await publish(s, "toast", "Toast")
        s.add(EmailPreference(email="yes@reader.test", marketing=True))
        s.add(EmailPreference(email="no@reader.test", marketing=False))

    await run(reg, db, "distribute.digest")  # not its day: nothing queued
    async with db.session() as s:
        assert (await s.execute(text("SELECT count(*) FROM emails"))).scalar_one() == 0

    await run(reg, db, "distribute.digest", {"force": True})
    async with db.session() as s:
        rows = (await s.execute(text("SELECT to_addr, category FROM emails"))).all()
        jobs = (
            await s.execute(text("SELECT count(*) FROM jobs WHERE name = 'notify.send_email'"))
        ).scalar_one()
    assert rows == [("yes@reader.test", "marketing")]
    assert jobs == 1


async def test_no_digest_in_a_week_with_nothing_published(parts, db):
    async with db.session() as s:
        s.add(EmailPreference(email="yes@reader.test", marketing=True))
    async with db.session() as s:
        assert await parts.site.send_weekly_digest(s) == {}


async def test_paywalled_types_are_marked_in_the_items(parts, db):
    from tsp_worker.content import published_items

    async with db.session() as s:
        await publish(s, "deep-dive", "Deep dive", type="analysis")
        await publish(s, "toast", "Toast")
    async with db.session() as s:
        items = {i.slug: i for i in await published_items(s, ORG, paywalled_types=["analysis"])}
        assert (items["deep-dive"].free, items["toast"].free) == (False, True)
        assert await published_items(s, "another-org") == []


async def test_translation_report_lists_missing_strings_and_items(parts, db, files):
    reg = build_registry(parts)
    async with db.session() as s:
        await publish(s, "dal", "Yellow dal", hindi="पीली दाल")
        await publish(s, "toast", "Toast")
    await run(reg, db, "i18n.report")
    day = datetime.now(UTC).date().isoformat()
    report = json.loads(await files.get(f"reports/i18n/{day}.json"))
    assert report["strings_missing"] == {"hi": []}  # the built-in catalog is complete
    assert report["items_missing"] == [
        {"id": report["items_missing"][0]["id"], "slug": "toast", "missing": ["hi"]}
    ]


# -- the real worker loop -------------------------------------------------------------------------


async def test_the_worker_runs_due_schedules(parts, db):
    await seeded(parts)
    reg = build_registry(parts)
    worker = Worker(reg, db, concurrency=8)
    await worker.sync_schedules()
    async with db.session() as s:
        n = (await s.execute(text("SELECT count(*) FROM cron_jobs"))).scalar_one()
        await s.execute(
            text(
                "UPDATE cron_jobs SET next_run_at = now() - interval '1 minute' "
                "WHERE name IN ('graph-ingest', 'distribute-site', 'i18n-report')"
            )
        )
    assert n == len(reg.schedules)
    while await worker.run_once():
        pass
    async with db.session() as s:
        done = dict((await s.execute(text("SELECT name, status FROM jobs ORDER BY name"))).all())
    assert done == {"graph.ingest": "done", "distribute.site": "done", "i18n.report": "done"}


async def test_weekly_digest_uses_the_language_a_reader_chose(parts, db):
    async with db.session() as s:
        await publish(s, "toast", "Toast")
        s.add(EmailPreference(email="a@reader.test", marketing=True, lang="hi"))
        s.add(EmailPreference(email="b@reader.test", marketing=True, lang="fr"))  # not published
        s.add(EmailPreference(email="c@reader.test", marketing=True))
    async with db.session() as s:
        counts = await parts.site.send_weekly_digest(s)
    assert counts == {"hi": 1, "en": 2}


async def test_an_embargoed_story_is_left_out_of_the_site_files(db):
    from datetime import timedelta

    from tsp_worker.content import published_items

    async with db.session() as s:
        await publish(s, "open", "Open story")
        held = await publish(s, "held", "Held story")
        await CmsService(s).set_embargo(ORG, held.id, datetime.now(UTC) + timedelta(days=1), BO)
    async with db.session() as s:
        assert [i.slug for i in await published_items(s, ORG)] == ["open"]
        await CmsService(s).set_embargo(ORG, held.id, None, BO)
    async with db.session() as s:
        assert {i.slug for i in await published_items(s, ORG)} == {"open", "held"}


async def test_weekly_digest_follows_topics_and_the_send_hour(parts, db):
    from sqlalchemy import select
    from tsp.jobs.models import Job
    from tsp.notify.models import Email

    now = datetime(2026, 3, 4, 7, 0, tzinfo=UTC)
    async with db.session() as s:
        item = await publish(s, "toast", "Toast")
        await CmsService(s).set_topics(ORG, item.id, ["Breakfast"], ANN)
        s.add(EmailPreference(email="all@reader.test", marketing=True))
        s.add(EmailPreference(email="food@reader.test", marketing=True, topics=["breakfast"]))
        s.add(EmailPreference(email="sport@reader.test", marketing=True, topics=["sport"]))
        s.add(
            EmailPreference(
                email="eve@reader.test", marketing=True, send_hour=18, tz="Asia/Kolkata"
            )
        )
    async with db.session() as s:
        counts = await parts.site.send_weekly_digest(s, now=now)
    assert counts == {"en": 3}  # sport@ has no matching story
    async with db.session() as s:
        mails = {m.to_addr: m.id for m in (await s.execute(select(Email))).scalars()}
        assert set(mails) == {"all@reader.test", "food@reader.test", "eve@reader.test"}
        runs = {j.payload["email_id"]: j.run_at for j in (await s.execute(select(Job))).scalars()}
    assert runs[mails["eve@reader.test"]] == datetime(2026, 3, 4, 12, 30, tzinfo=UTC)
