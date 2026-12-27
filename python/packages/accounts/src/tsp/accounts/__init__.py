"""Users, organizations, memberships, invites and customer API keys."""

from pathlib import Path

from .models import ApiKey, Invite, Membership, Org, OrgRole, SsoConnection, SsoDomain, User
from .roles import RoleError, Roles
from .service import (
    Accounts,
    AccountsError,
    ApiKeyInfo,
    ForbiddenError,
    InviteLimitError,
    NotFoundError,
    OwnershipError,
    SeatLimitError,
    has_role,
)
from .settings import OrgSettings, SettingError
from .sso import DomainTakenError, Sso, SsoError, SsoRequiredError, provider_of

__all__ = [
    "Accounts",
    "AccountsError",
    "DomainTakenError",
    "ApiKey",
    "ApiKeyInfo",
    "ForbiddenError",
    "Invite",
    "InviteLimitError",
    "Membership",
    "NotFoundError",
    "Org",
    "OrgRole",
    "OrgSettings",
    "RoleError",
    "Roles",
    "OwnershipError",
    "SeatLimitError",
    "SettingError",
    "Sso",
    "SsoConnection",
    "SsoDomain",
    "SsoError",
    "SsoRequiredError",
    "provider_of",
    "User",
    "has_role",
    "migrations_path",
]


def migrations_path() -> Path:
    """Alembic version folder; pass this module to ``tsp.db.upgrade(modules=["tsp.accounts"])``."""
    return Path(__file__).parent / "migrations" / "versions"
