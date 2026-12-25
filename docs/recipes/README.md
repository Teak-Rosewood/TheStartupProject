# Recipes

Short how-tos for the changes you make most often. Every recipe runs in a test (`python/examples/tests/test_recipes_run.py`): blocks marked `file=<path>` are written to a scratch folder, blocks marked `run` are executed there, and a failed `assert` fails the test. Copy the files to the places the comments name.

## Add a payment plan

Plans live in `plans.toml` (the sample API's is `python/apps/api/plans.toml`), in paise with GST included, and are synced to the database on every start. Create the matching plan in the Razorpay dashboard and paste its id as `provider_plan_id` ([payments](../modules/payments.md)).

```toml file=plans.toml
[[plan]]
code = "team_monthly"
name = "Team (monthly)"
kind = "subscription"
amount = 249900
interval = "month"
provider_plan_id = "plan_REPLACE_ME"
features = { seats = 25, exports = true }
```

```python run
from tsp.payments import load_plans

(plan,) = load_plans("plans.toml")
assert (plan.code, plan.amount, plan.features["seats"]) == ("team_monthly", 249900, 25)
```

A plan feature (`seats` here) is read with `Entitlements`; to cap something new, name it in the plan and check it where the work happens.

## Add a language to the messages

The newsletter, share cards and AI-image label ship with English and Hindi. Put your own messages, or a new language, in `locales/<lang>/messages.po` and load the folder with `Catalog` ([languages](../modules/i18n.md)).

```text file=locales/mr/messages.po
msgid ""
msgstr ""
"Content-Type: text/plain; charset=UTF-8\n"

msgid "newsletter.subject"
msgstr "या आठवड्यात: {count} नवीन पाककृती"
```

```python run
from tsp.i18n import Catalog

cat = Catalog("locales")
assert "mr" in cat.languages
assert cat.t("newsletter.subject", "mr", count=3) == "या आठवड्यात: 3 नवीन पाककृती"
```

Then add the language to the site's language list, and have a speaker read the messages before you offer it.

## Add a source connector

A connector names a source and its streams and returns the strategies that fetch them, in the order to try them ([sources](../modules/sources.md#writing-a-connector)). `python/packages/sources/examples/recipes_connector.py` is a complete one with saved-page tests.

```python run
from tsp.sources import Connector, get_connector, register_connector


@register_connector
class NoticesConnector(Connector):
    key = "notices-example"
    streams = ["notices"]

    def strategies(self):
        return {}  # HttpListStrategy(...), JsonApiStrategy(...): see the page above


assert get_connector("notices-example") is NoticesConnector
```

Add a row for it to the sources CSV (`key,name,url,strategies,schedule,rate_limit_rps`) and list its module in `TSP_SOURCES_CONNECTORS`.

## Add an AI workflow

A workflow is a small graph of steps. Each step runs as a job and its output is stored as a checkpoint, so a crash repeats only the step that was running ([pipeline](../modules/pipeline.md)).

```python run
from tsp.pipeline import Workflow

wf = Workflow("summarise", version=1)


@wf.step("collect")
async def collect(ctx, inp):
    return {"text": inp["text"]}


@wf.step("draft", after=["collect"], model="claude-haiku-5-5")
async def draft(ctx, got):
    return {"summary": await ctx.llm(messages=[{"role": "user", "content": got["text"]}])}


assert list(wf.steps) == ["collect", "draft"]
assert wf.steps["draft"].after == ("collect",)
```

Start it with `Runner.start`, which needs a database, a model client and `prices` for a budgeted run; `python/examples/content_site/flow.py` does that end to end.
