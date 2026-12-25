"""Read-only sqladmin views (extra ``admin``): pass ``PAYWALL_VIEWS`` to ``mount_admin(extra_views=...)``."""

from __future__ import annotations

from sqladmin import ModelView

from .models import Credit, Policy, Read, Unlock


class _ReadOnly(ModelView):
    can_create = can_edit = can_delete = can_export = False
    page_size = 50


class PolicyView(_ReadOnly, model=Policy):
    name, name_plural, icon = "Paywall policy", "Paywall policies", "fa-solid fa-lock"
    column_list = [
        Policy.org_id,
        Policy.name,
        Policy.free_items,
        Policy.window_days,
        Policy.wall,
        Policy.applies_to,
        Policy.require_account_after,
        Policy.per_topic,
        Policy.active,
        Policy.created_at,
    ]
    column_searchable_list = [Policy.name, Policy.org_id]
    column_default_sort = [(Policy.created_at, True)]


class ReadView(_ReadOnly, model=Read):
    name, name_plural, icon = "Paywall read", "Paywall reads", "fa-solid fa-book-open"
    column_list = [Read.at, Read.org_id, Read.item_id, Read.user_id, Read.meter_id]
    column_searchable_list = [Read.item_id, Read.user_id]
    column_default_sort = [(Read.id, True)]


class UnlockView(_ReadOnly, model=Unlock):
    name, name_plural, icon = "Paywall unlock", "Paywall unlocks", "fa-solid fa-unlock"
    column_list = [Unlock.at, Unlock.org_id, Unlock.item_id, Unlock.subject, Unlock.via]
    column_searchable_list = [Unlock.item_id, Unlock.subject]
    column_default_sort = [(Unlock.id, True)]


class CreditView(_ReadOnly, model=Credit):
    name, name_plural, icon = "Reading credit", "Reading credits", "fa-solid fa-coins"
    column_list = [Credit.org_id, Credit.user_id, Credit.balance]
    column_searchable_list = [Credit.user_id]


PAYWALL_VIEWS = [PolicyView, ReadView, UnlockView, CreditView]

# sqladmin derives ``identity`` from the model class name and ignores one set in the class body.
# Gift links are left out: their token hashes are secrets.
for _view, _identity in zip(
    PAYWALL_VIEWS,
    ("paywall-policy", "paywall-read", "paywall-unlock", "paywall-credit"),
    strict=True,
):
    _view.identity = _identity
