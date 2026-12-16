"""Read-only sqladmin views (extra ``admin``): pass ``GRAPH_VIEWS`` to ``mount_admin(extra_views=...)``.

The sample API does not mount the graph; a product that does adds these views to its console."""

from __future__ import annotations

from sqladmin import ModelView

from .models import Claim, Document, Entity, Link, Series


class _ReadOnly(ModelView):
    can_create = can_edit = can_delete = can_export = False
    page_size = 50


class EntityView(_ReadOnly, model=Entity):
    name, name_plural, icon = "Graph entity", "Graph entities", "fa-solid fa-circle-nodes"
    column_list = [Entity.org_id, Entity.kind, Entity.name, Entity.created_at]
    column_searchable_list = [Entity.name]
    column_default_sort = [(Entity.created_at, True)]


class DocumentView(_ReadOnly, model=Document):
    name, name_plural, icon = "Graph document", "Graph documents", "fa-solid fa-file"
    column_list = [
        Document.org_id,
        Document.title,
        Document.kind,
        Document.tier,
        Document.lang,
        Document.published_at,
        Document.source_ref,
        Document.created_at,
    ]
    column_searchable_list = [Document.title, Document.source_ref]
    column_default_sort = [(Document.created_at, True)]


class ClaimView(_ReadOnly, model=Claim):
    name, name_plural, icon = "Graph claim", "Graph claims", "fa-solid fa-quote-left"
    column_list = [
        Claim.org_id,
        Claim.text,
        Claim.predicate,
        Claim.subject_id,
        Claim.document_id,
        Claim.confidence,
        Claim.status,
        Claim.extracted_by,
        Claim.created_at,
    ]
    column_searchable_list = [Claim.text, Claim.predicate]
    column_default_sort = [(Claim.created_at, True)]


class LinkView(_ReadOnly, model=Link):
    name, name_plural, icon = "Graph link", "Graph links", "fa-solid fa-link"
    column_list = [
        Link.org_id,
        Link.src_kind,
        Link.src_id,
        Link.rel,
        Link.dst_kind,
        Link.dst_id,
        Link.valid_from,
        Link.valid_to,
        Link.created_at,
    ]
    column_searchable_list = [Link.rel]
    column_default_sort = [(Link.created_at, True)]


class SeriesView(_ReadOnly, model=Series):
    name, name_plural, icon = "Graph series", "Graph series", "fa-solid fa-chart-line"
    column_list = [
        Series.org_id,
        Series.key,
        Series.name,
        Series.unit,
        Series.frequency,
        Series.source_ref,
        Series.created_at,
    ]
    column_searchable_list = [Series.key, Series.name]
    column_default_sort = [(Series.created_at, True)]


GRAPH_VIEWS = [EntityView, DocumentView, ClaimView, LinkView, SeriesView]

# sqladmin derives ``identity`` from the model class name and ignores one set in the class body.
for _view, _identity in zip(
    GRAPH_VIEWS,
    ("graph-entity", "graph-document", "graph-claim", "graph-link", "graph-series"),
    strict=True,
):
    _view.identity = _identity
