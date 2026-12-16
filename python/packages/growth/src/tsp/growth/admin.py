"""Read-only sqladmin view (extra ``admin``): pass ``GROWTH_VIEWS`` to ``mount_admin(extra_views=...)``."""

from __future__ import annotations

from sqladmin import ModelView

from .models import Feedback


class FeedbackView(ModelView, model=Feedback):
    name, name_plural, identity, icon = (
        "Feedback",
        "Feedback",
        "growth-feedback",
        "fa-solid fa-comment-dots",
    )
    can_create = can_edit = can_delete = can_export = False
    page_size = 50
    column_list = [
        Feedback.created_at,
        Feedback.kind,
        Feedback.message,
        Feedback.path,
        Feedback.user_sub,
    ]
    column_searchable_list = [Feedback.message, Feedback.user_sub]
    column_sortable_list = [Feedback.created_at, Feedback.kind]
    column_default_sort = [(Feedback.created_at, True)]


GROWTH_VIEWS = [FeedbackView]
