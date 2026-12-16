"""Read-only sqladmin views (extra ``admin``): pass ``PIPELINE_VIEWS`` to ``mount_admin(extra_views=...)``."""

from __future__ import annotations

from sqladmin import ModelView

from .models import EvalRun, Event, Prompt, Run, Step


class _ReadOnly(ModelView):
    can_create = can_edit = can_delete = can_export = False
    page_size = 50


class RunView(_ReadOnly, model=Run):
    name, name_plural, icon = "Pipeline run", "Pipeline runs", "fa-solid fa-diagram-project"
    column_list = [
        Run.started_at,
        Run.org_id,
        Run.workflow,
        Run.version,
        Run.status,
        Run.budget_usd,
        Run.spent_usd,
        Run.finished_at,
    ]
    column_searchable_list = [Run.workflow, Run.org_id]
    column_default_sort = [(Run.started_at, True)]


class StepView(_ReadOnly, model=Step):
    name, name_plural, icon = "Pipeline step", "Pipeline steps", "fa-solid fa-shoe-prints"
    column_list = [
        Step.started_at,
        Step.run_id,
        Step.name,
        Step.attempt,
        Step.status,
        Step.model,
        Step.prompt_key,
        Step.prompt_version,
        Step.tokens_in,
        Step.tokens_out,
        Step.cost_usd,
    ]
    column_searchable_list = [Step.name, Step.prompt_key]
    column_default_sort = [(Step.started_at, True)]


class EventView(_ReadOnly, model=Event):
    name, name_plural, icon = "Pipeline event", "Pipeline events", "fa-solid fa-list-ol"
    column_list = [Event.at, Event.run_id, Event.step, Event.kind]
    column_searchable_list = [Event.kind]
    column_default_sort = [(Event.id, True)]


class PromptView(_ReadOnly, model=Prompt):
    name, name_plural, icon = "Prompt", "Prompts", "fa-solid fa-file-lines"
    column_list = [
        Prompt.key,
        Prompt.version,
        Prompt.model_hint,
        Prompt.created_by,
        Prompt.created_at,
        Prompt.notes,
    ]
    column_searchable_list = [Prompt.key]
    column_default_sort = [(Prompt.key, False), (Prompt.version, True)]


class EvalRunView(_ReadOnly, model=EvalRun):
    name, name_plural, icon = (
        "Prompt evaluation",
        "Prompt evaluations",
        "fa-solid fa-scale-balanced",
    )
    column_list = [
        EvalRun.created_at,
        EvalRun.suite,
        EvalRun.prompt_key,
        EvalRun.prompt_version,
        EvalRun.model,
        EvalRun.score,
        EvalRun.baseline_score,
        EvalRun.passed,
    ]
    column_searchable_list = [EvalRun.suite, EvalRun.prompt_key]
    column_default_sort = [(EvalRun.created_at, True)]


PIPELINE_VIEWS = [RunView, StepView, EventView, PromptView, EvalRunView]

# sqladmin derives ``identity`` from the model class name and ignores one set in the class body.
for _view, _identity in zip(
    PIPELINE_VIEWS,
    ("pipeline-run", "pipeline-step", "pipeline-event", "pipeline-prompt", "pipeline-eval"),
    strict=True,
):
    _view.identity = _identity
