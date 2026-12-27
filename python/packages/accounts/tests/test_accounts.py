import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from tsp.accounts import (
    Accounts,
    ForbiddenError,
    InviteLimitError,
    NotFoundError,
    OwnershipError,
    SeatLimitError,
    has_role,
)
from tsp.accounts.models import ApiKey, Invite, Membership, User
from tsp.accounts.service import InviteError
from tsp.audit import Actor, AuditLog
from tsp.compliance import Compliance
from tsp.db import all_orgs_scope, scope_all_orgs, scope_org

A, B, C = "sub-a", "sub-b", "sub-c"


@pytest.fixture
def acc():
    return Accounts()


async def user(acc, s, sub, email=None):
    return await acc.ensure_user(s, sub, email=email, email_verified=bool(email))


def test_role_order():
    assert (
        has_role("owner", "admin")
        and has_role("admin", "admin")
        and not has_role("member", "admin")
    )


async def test_two_owners_cannot_remove_each_other_at_once(db, acc):
    async with db.session() as s:
        await user(acc, s, A, "a@example.com")
        await user(acc, s, B, "b@example.com")
        org = await acc.create_org(s, A, "Acme")
        _, token = await acc.invite(s, org.id, A, "b@example.com")
        await acc.accept_invite(s, token, B, "b@example.com")
        await acc.set_role(s, org.id, A, B, "owner")

    async def remove(actor: str, target: str) -> None:
        async with db.session() as s:
            await acc.remove_member(s, org.id, actor, target)
            await asyncio.sleep(0.2)  # hold the transaction open while the other one runs

    results = await asyncio.gather(remove(A, B), remove(B, A), return_exceptions=True)
    assert sum(r is None for r in results) == 1
    async with db.session() as s:
        await scope_org(s, org.id)
        assert [m.role for m, _ in await acc.members(s, org.id)] == ["owner"]


async def test_ensure_user_is_idempotent_and_stores_only_verified_email(db, acc):
    async with db.session() as s:
        u = await acc.ensure_user(s, A, email="Ann@Example.com", email_verified=False)
        assert u.email is None
    async with db.session() as s:
        u = await acc.ensure_user(s, A, email="Ann@Example.com", email_verified=True, name="Ann")
        assert (u.email, u.name) == ("ann@example.com", "Ann")
        again = await acc.ensure_user(s, A)
        assert again.sub == u.sub


async def test_org_creation_makes_owner_and_unique_slugs(db, acc):
    async with db.session() as s:
        await user(acc, s, A)
        o1 = await acc.create_org(s, A, "Acme Inc")
        o2 = await acc.create_org(s, A, "Acme Inc")
        assert o1.slug == "acme-inc" and o2.slug.startswith("acme-inc-") and o1.slug != o2.slug
        assert [r for _, r in await acc.list_orgs(s, A)] == ["owner", "owner"]


async def test_non_members_cannot_even_see_an_org(db, acc):
    async with db.session() as s:
        await user(acc, s, A)
        await user(acc, s, B)
        org = await acc.create_org(s, A, "Secret")
        with pytest.raises(NotFoundError):
            await acc.require_membership(s, org.id, B)


async def test_roles_and_last_owner_protection(db, acc):
    async with db.session() as s:
        for sub in (A, B, C):
            await user(acc, s, sub)
        org = await acc.create_org(s, A, "Acme")
        inv, tok = await acc.invite(s, org.id, A, "b@example.com")
    async with db.session() as s:
        await acc.ensure_user(s, B, email="b@example.com", email_verified=True)
        await acc.accept_invite(s, tok, B, "b@example.com")
    async with db.session() as s:
        with pytest.raises(ForbiddenError):  # a plain member cannot change roles
            await acc.set_role(s, org.id, B, A, "member")
        await acc.set_role(s, org.id, A, B, "admin")
        with pytest.raises(ForbiddenError):  # admins cannot create owners
            await acc.set_role(s, org.id, B, B, "owner")
        with pytest.raises(OwnershipError):  # the last owner cannot step down or leave
            await acc.set_role(s, org.id, A, A, "member")
        with pytest.raises(OwnershipError):
            await acc.remove_member(s, org.id, A, A)
        await acc.set_role(s, org.id, A, B, "owner")
        await acc.set_role(s, org.id, A, A, "member")  # now allowed: B is also an owner


async def test_invite_rules(db, acc):
    async with db.session() as s:
        await user(acc, s, A)
        await user(acc, s, B)
        org = await acc.create_org(s, A, "Acme")
        inv, tok = await acc.invite(s, org.id, A, "Bea@Example.com", "admin")
        assert inv.token_hash != tok and tok not in str(
            inv.__dict__.values()
        )  # only a hash is stored
        with pytest.raises(ForbiddenError):
            await acc.invite(s, org.id, A, "x@example.com", "owner")
    async with db.session() as s:
        with pytest.raises(InviteError, match="different email"):
            await acc.accept_invite(s, tok, B, "mallory@example.com")
        with pytest.raises(InviteError):
            await acc.accept_invite(s, "not-a-token", B, "bea@example.com")
        m = await acc.accept_invite(s, tok, B, "bea@example.com")
        assert m.role == "admin"
    async with db.session() as s:
        with pytest.raises(InviteError):  # single use
            await acc.accept_invite(s, tok, B, "bea@example.com")


async def test_an_organization_can_send_only_so_many_invites_a_day(db):
    acc = Accounts(invites_per_day=2)
    async with db.session() as s:
        await user(acc, s, A)
        org = await acc.create_org(s, A, "Acme")
        other = await acc.create_org(s, A, "Other")
        await acc.invite(s, org.id, A, "one@example.com")
        await acc.invite(s, org.id, A, "two@example.com")
        with pytest.raises(InviteLimitError, match="2 invites"):
            await acc.invite(s, org.id, A, "three@example.com")
        await acc.invite(s, other.id, A, "one@example.com")  # the cap is per organization
        # invites older than a day no longer count
        await scope_org(s, org.id)
        await s.execute(
            text("UPDATE invites SET created_at = now() - interval '25 hours' WHERE org_id = :o"),
            {"o": org.id},
        )
        await acc.invite(s, org.id, A, "three@example.com")
    with pytest.raises(ValueError):
        Accounts(invites_per_day=0)
    assert Accounts(invites_per_day=None).invites_per_day is None


async def test_parallel_invites_cannot_pass_the_daily_cap(db):
    acc = Accounts(invites_per_day=3)
    async with db.session() as s:
        await user(acc, s, A)
        org_id = (await acc.create_org(s, A, "Acme")).id

    async def one(i):
        try:
            async with db.session() as s:
                await acc.invite(s, org_id, A, f"p{i}@example.com")
            return True
        except InviteLimitError:
            return False

    results = await asyncio.gather(*(one(i) for i in range(8)))
    assert results.count(True) == 3
    async with db.session() as s:
        await scope_all_orgs(s)
        count = (
            await s.execute(text("SELECT count(*) FROM invites WHERE org_id = :o"), {"o": org_id})
        ).scalar_one()
    assert count == 3


async def test_expired_and_revoked_invites(db):
    acc = Accounts(invite_ttl=timedelta(seconds=-1))
    async with db.session() as s:
        await user(acc, s, A)
        org = await acc.create_org(s, A, "Acme")
        _, tok = await acc.invite(s, org.id, A, "b@example.com")
    async with db.session() as s:
        with pytest.raises(InviteError):
            await acc.accept_invite(s, tok, B, "b@example.com")
    acc2 = Accounts()
    async with db.session() as s:
        inv, tok2 = await acc2.invite(s, org.id, A, "b@example.com")
        await acc2.revoke_invite(s, org.id, A, inv.id)
    async with db.session() as s:
        with pytest.raises(InviteError):
            await acc2.accept_invite(s, tok2, B, "b@example.com")


async def test_api_keys_are_hashed_scoped_and_revocable(db, acc):
    async with db.session() as s:
        await user(acc, s, A)
        org = await acc.create_org(s, A, "Acme")
        key, raw = await acc.create_api_key(s, org.id, A, "ci", ["chat"])
        assert (
            raw.startswith("tsp_")
            and raw.split("_", 2)[2] not in key.key_hash
            and len(key.key_hash) == 64
        )
    async with db.session() as s:
        info = await acc.verify_api_key(s, raw)
        assert info and info.org_id == org.id and info.scopes == ["chat"]
        assert await acc.verify_api_key(s, raw[:-1] + ("A" if raw[-1] != "A" else "B")) is None
        assert await acc.verify_api_key(s, "tsp_deadbeef_" + "x" * 30) is None
        assert await acc.verify_api_key(s, "garbage") is None
        await acc.revoke_api_key(s, org.id, A, key.id)
    async with db.session() as s:
        assert await acc.verify_api_key(s, raw) is None


async def test_only_admins_manage_keys(db, acc):
    async with db.session() as s:
        await user(acc, s, A)
        await user(acc, s, B)
        org = await acc.create_org(s, A, "Acme")
        _, tok = await acc.invite(s, org.id, A, "b@example.com", "member")
    async with db.session() as s:
        await acc.accept_invite(s, tok, B, "b@example.com")
    async with db.session() as s:
        with pytest.raises(ForbiddenError):
            await acc.create_api_key(s, org.id, B, "nope")


async def test_mutations_are_audited(db, acc):
    async with db.session() as s:
        await user(acc, s, A)
        org = await acc.create_org(s, A, "Acme")
        await acc.create_api_key(s, org.id, A, "k")
        await acc.set_disabled(s, A, True, actor=Actor("admin", "support"), reason="abuse")
    async with db.session() as s:
        actions = (await s.execute(select(AuditLog.action).order_by(AuditLog.id))).scalars().all()
    assert actions == ["org.created", "api_key.created", "user.disabled"]


async def test_compliance_export_and_erase(db, acc):
    registry = SimpleNamespace(exporters={}, erasers={}, evidence={})
    registry.register_exporter = lambda n, f: registry.exporters.__setitem__(n, f)
    registry.register_eraser = lambda n, f, **_: registry.erasers.__setitem__(n, f)
    registry.register_evidence = lambda n, f: registry.evidence.__setitem__(n, f)
    acc.register_with_compliance(registry)
    async with db.session() as s:
        await user(acc, s, A, "a@example.com")
        await user(acc, s, B, "b@example.com")
        solo = await acc.create_org(s, A, "Solo")
        shared = await acc.create_org(s, B, "Shared")
        _, tok = await acc.invite(s, shared.id, B, "a@example.com")
    async with db.session() as s:
        await acc.accept_invite(s, tok, A, "a@example.com")
        data = await registry.exporters["accounts"](s, A)
        assert {o["name"] for o in data["organizations"]} == {"Solo", "Shared"}
        await registry.erasers["accounts"](s, A)
        await registry.erasers["profile"](s, A)
    async with db.session() as s:
        u = await s.get(User, A)
        assert u.email is None and u.deleted_at is not None
        assert (
            await s.execute(
                text("select deleted_at is not null from orgs where id = :i"), {"i": solo.id}
            )
        ).scalar_one()
        assert await acc.list_orgs(s, B) == [
            (await s.get(__import__("tsp.accounts", fromlist=["Org"]).Org, shared.id), "owner")
        ]


async def test_erasers_added_after_accounts_still_find_the_email(db, acc):
    compliance = Compliance(None)
    acc.register_with_compliance(compliance)
    seen = []

    async def mail_records(session, sub):
        user = await session.get(User, sub)
        seen.append(user.email)

    compliance.register_eraser("mail", mail_records)
    async with db.session() as s:
        await user(acc, s, A, "a@example.com")
    async with db.session() as s:
        for name, erase in compliance.erasers():
            if name != "compliance":  # its own tables aren't in this schema
                await erase(s, A)
    assert seen == ["a@example.com"]
    async with db.session() as s:
        gone = await s.get(User, A)
        assert gone.email is None and gone.deleted_at is not None


async def test_access_review_evidence_lists_roles_and_keys_without_personal_data(db, acc):
    registry = SimpleNamespace(evidence={})
    registry.register_exporter = lambda n, f: None
    registry.register_eraser = lambda n, f, **_: None
    registry.register_evidence = lambda n, f: registry.evidence.__setitem__(n, f)
    acc.register_with_compliance(registry)
    async with db.session() as s:
        await user(acc, s, A, "a@example.com")
        org = await acc.create_org(s, A, "Acme")
        key, secret = await acc.create_api_key(s, org.id, A, "ci")
    async with db.session() as s:
        async with all_orgs_scope(s):
            members = await registry.evidence["org-members"](s, None)
            keys = await registry.evidence["api-keys"](s, None)
            sso = await registry.evidence["sso-connections"](s, None)
    assert [(m["org"], m["user"], m["role"], m["disabled"]) for m in members["members"]] == [
        (org.id, A, "owner", False)
    ]
    assert [(k["id"], k["created_by"], k["revoked_at"]) for k in keys["keys"]] == [
        (key.id, A, None)
    ]
    text_of = f"{members} {keys} {sso}"
    assert "a@example.com" not in text_of and secret not in text_of and key.key_hash not in text_of
    assert sso == {"connections": []}


async def test_cannot_delete_a_sole_owner_who_still_has_a_team(db, acc):
    registry = SimpleNamespace(exporters={}, erasers={})
    registry.register_exporter = lambda n, f: None
    registry.register_eraser = lambda n, f, **_: registry.erasers.__setitem__(n, f)
    registry.register_evidence = lambda n, f: None
    acc.register_with_compliance(registry)
    async with db.session() as s:
        await user(acc, s, A)
        await user(acc, s, B, "b@example.com")
        org = await acc.create_org(s, A, "Team")
        _, tok = await acc.invite(s, org.id, A, "b@example.com")
    async with db.session() as s:
        await acc.accept_invite(s, tok, B, "b@example.com")
    async with db.session() as s:
        with pytest.raises(OwnershipError, match="transfer ownership"):
            await registry.erasers["accounts"](s, A)


async def test_deleting_an_account_reports_each_organization_that_closes_with_it(db):
    closed, fail = [], False

    async def close(session, org_id, sub):
        if fail:
            raise RuntimeError("gateway down")
        closed.append((org_id, sub))

    acc = Accounts(org_closed_hook=close)
    registry = SimpleNamespace(erasers={})
    registry.register_exporter = lambda n, f: None
    registry.register_eraser = lambda n, f, **_: registry.erasers.__setitem__(n, f)
    registry.register_evidence = lambda n, f: None
    acc.register_with_compliance(registry)
    async with db.session() as s:
        await user(acc, s, A)
        await user(acc, s, B, "b@example.com")
        shared = await acc.create_org(s, B, "Shared")
        _, tok = await acc.invite(s, shared.id, B, "a@example.com")
        own = [(await acc.create_org(s, A, "Solo")).id]
    async with db.session() as s:
        await acc.accept_invite(s, tok, A, "a@example.com")
    fail = True
    with pytest.raises(RuntimeError):
        async with db.session() as s:
            await registry.erasers["accounts"](s, A)
    fail = False
    async with db.session() as s:
        await registry.erasers["accounts"](s, A)
    assert closed == [(org_id, A) for org_id in own]  # not the one with another member


async def test_memberships_invites_and_keys_are_isolated_by_organization(db):
    acc = Accounts()
    async with db.session() as s:
        await user(acc, s, A)
        await user(acc, s, B)
        acme = await acc.create_org(s, A, "Acme")
        other = await acc.create_org(s, B, "Other")
        await acc.invite(s, acme.id, A, "x@example.com")
        _, raw = await acc.create_api_key(s, other.id, B, "ci")
    async with db.session() as s:
        orgs = select(Membership.org_id).order_by(Membership.org_id)
        assert (await s.execute(orgs)).scalars().all() == []  # no scope: nothing
        await scope_org(s, acme.id)
        assert (await s.execute(orgs)).scalars().all() == [acme.id]
        assert (await s.execute(select(ApiKey))).scalars().all() == []
        # Lookups that start from a person or a key still find their rows, and give the scope back.
        assert [o.id for o, _ in await acc.list_orgs(s, B)] == [other.id]
        assert await acc.membership(s, other.id, B) is not None
        assert (await s.execute(orgs)).scalars().all() == [acme.id]
        info = await acc.verify_api_key(s, raw)
        assert info is not None and info.org_id == other.id
    async with db.session() as s:
        await scope_org(s, acme.id)
        s.add(
            Invite(
                org_id=other.id,
                email="y@example.com",
                role="member",
                token_hash="h",
                invited_by=A,
                expires_at=datetime.now(UTC),
            )
        )
        with pytest.raises(DBAPIError, match="row-level security"):
            await s.flush()
        await s.rollback()


async def test_pending_invites_leave_out_accepted_revoked_and_expired(db, acc):
    async with db.session() as s:
        await user(acc, s, A)
        await user(acc, s, B)
        org = await acc.create_org(s, A, "Acme")
        accepted, tok = await acc.invite(s, org.id, A, "b@example.com")
        revoked, _ = await acc.invite(s, org.id, A, "c@example.com")
        await acc.revoke_invite(s, org.id, A, revoked.id)
        waiting, _ = await acc.invite(s, org.id, A, "d@example.com", "admin")
    async with db.session() as s:
        await acc.accept_invite(s, tok, B, "b@example.com")
    async with db.session() as s:
        stale, _ = await Accounts(invite_ttl=timedelta(seconds=-1)).invite(
            s, org.id, A, "e@example.com"
        )
    async with db.session() as s:
        assert [(i.id, i.role) for i in await acc.pending_invites(s, org.id, A)] == [
            (waiting.id, "admin")
        ]
        with pytest.raises(ForbiddenError):
            await acc.pending_invites(s, org.id, B)  # a plain member


async def test_seat_limit_counts_members_and_open_invites(db):
    limits: dict[str, int | None] = {}

    async def hook(session, org_id):
        return limits.get(org_id)

    acc = Accounts(seat_limit_hook=hook)
    async with db.session() as s:
        await user(acc, s, A)
        await user(acc, s, B, "b@example.com")
        org = await acc.create_org(s, A, "Acme")
        for n in range(5):  # no limit yet
            await acc.invite(s, org.id, A, f"x{n}@example.com")
        limits[org.id] = 3
    async with db.session() as s:
        with pytest.raises(SeatLimitError, match="3 seats"):
            await acc.invite(s, org.id, A, "late@example.com")
    async with db.session() as s:
        for inv in await acc.pending_invites(s, org.id, A):
            await acc.revoke_invite(s, org.id, A, inv.id)
        _, tok = await acc.invite(s, org.id, A, "b@example.com")
        await acc.invite(s, org.id, A, "c@example.com")  # owner + two open invites = 3
        assert await acc.seats(s, org.id) == (3, 3)
        with pytest.raises(SeatLimitError):
            await acc.invite(s, org.id, A, "d@example.com")
        await acc.accept_invite(s, tok, B, "b@example.com")  # the invite held its seat
        assert await acc.seats(s, org.id) == (3, 3)
        limits[org.id] = 1  # plan downgraded after the invite went out
        limits[org.id] = 5
        _, tok3 = await acc.invite(s, org.id, A, "d@example.com")
        limits[org.id] = 3  # plan downgraded after the invite went out: 4 seats in use
        await user(acc, s, C, "d@example.com")
        with pytest.raises(SeatLimitError):
            await acc.accept_invite(s, tok3, C, "d@example.com")


async def test_rename_and_delete_org(db, acc):
    async with db.session() as s:
        await user(acc, s, A)
        await user(acc, s, B, "b@example.com")
        org = await acc.create_org(s, A, "Acme")
        _, tok = await acc.invite(s, org.id, A, "b@example.com")
        await acc.accept_invite(s, tok, B, "b@example.com")
        with pytest.raises(ForbiddenError):
            await acc.rename_org(s, org.id, B, "Hijacked")
        renamed = await acc.rename_org(s, org.id, A, "  Acme Inc  ")
        assert renamed.name == "Acme Inc" and renamed.slug == org.slug
        with pytest.raises(ForbiddenError):
            await acc.delete_org(s, org.id, B)
        await acc.delete_org(s, org.id, A)
        assert await acc.list_orgs(s, A) == []
        with pytest.raises(NotFoundError):
            await acc.rename_org(s, org.id, A, "Again")


async def test_transfer_ownership(db, acc):
    async with db.session() as s:
        for sub in (A, B, C):
            await user(acc, s, sub, f"{sub}@example.com")
        org = await acc.create_org(s, A, "Acme")
        _, tok = await acc.invite(s, org.id, A, f"{B}@example.com")
        await acc.accept_invite(s, tok, B, f"{B}@example.com")
        with pytest.raises(ForbiddenError):  # not an owner
            await acc.transfer_ownership(s, org.id, B, A, confirm=org.slug)
        with pytest.raises(ForbiddenError):  # wrong confirmation
            await acc.transfer_ownership(s, org.id, A, B, confirm="nope")
        with pytest.raises(OwnershipError):  # to oneself
            await acc.transfer_ownership(s, org.id, A, A, confirm=org.slug)
        with pytest.raises(NotFoundError):  # not a member
            await acc.transfer_ownership(s, org.id, A, C, confirm=org.slug)
        await acc.transfer_ownership(s, org.id, A, B, confirm=org.slug)
        roles = {m.user_sub: m.role for m, _ in await acc.members(s, org.id)}
        assert roles == {A: "admin", B: "owner"}
        entry = (
            await s.execute(select(AuditLog).where(AuditLog.action == "org.ownership_transferred"))
        ).scalar_one()
        assert entry.actor_sub == A


async def _team(db, acc):
    async with db.session() as s:
        for sub in (A, B, C):
            await user(acc, s, sub, f"{sub}@example.com")
        org = await acc.create_org(s, A, "Acme")
        for sub, role in ((B, "member"), (C, "admin")):
            _, tok = await acc.invite(s, org.id, A, f"{sub}@example.com", role)
            await acc.accept_invite(s, tok, sub, f"{sub}@example.com")
    return org


async def test_suspended_member_is_locked_out_until_reactivated(db, acc):
    org = await _team(db, acc)
    async with db.session() as s:
        _, key = await acc.create_api_key(s, org.id, A, "owner key")
    async with db.session() as s:
        await acc.suspend_member(s, org.id, C, B, reason="left the project")
        with pytest.raises(ForbiddenError, match="suspended"):
            await acc.require_membership(s, org.id, B)
        assert {m.user_sub: m.suspended_at is not None for m, _ in await acc.members(s, org.id)}[B]
        await acc.reactivate_member(s, org.id, C, B)
        assert (await acc.require_membership(s, org.id, B)).role == "member"


async def test_suspension_rules(db, acc):
    org = await _team(db, acc)
    async with db.session() as s:
        with pytest.raises(OwnershipError):
            await acc.suspend_member(s, org.id, A, A)
        with pytest.raises(OwnershipError):
            await acc.suspend_member(s, org.id, C, A)  # an owner must be demoted first
        with pytest.raises(ForbiddenError):
            await acc.suspend_member(s, org.id, B, C)  # a member cannot suspend anyone
        with pytest.raises(NotFoundError):
            await acc.suspend_member(s, org.id, A, "nobody")
        await acc.suspend_member(s, org.id, A, C)  # an owner may suspend an admin
        with pytest.raises(ForbiddenError):
            await acc.require_membership(s, org.id, C, "member")


async def test_a_suspended_members_api_keys_stop_working(db, acc):
    org = await _team(db, acc)
    async with db.session() as s:
        _, raw = await acc.create_api_key(s, org.id, C, "ci")
        assert await acc.verify_api_key(s, raw) is not None
        await acc.suspend_member(s, org.id, A, C)
        assert await acc.verify_api_key(s, raw) is None
        await acc.reactivate_member(s, org.id, A, C)
        assert await acc.verify_api_key(s, raw) is not None


async def test_offboarding_removes_the_member_and_revokes_their_keys(db):
    seen = []

    async def hook(s, org_id, sub):
        seen.append((org_id, sub))

    acc = Accounts(member_offboarded_hook=hook)
    org = await _team(db, acc)
    async with db.session() as s:
        _, mine = await acc.create_api_key(s, org.id, C, "ci")
        _, theirs = await acc.create_api_key(s, org.id, A, "owner key")
        assert await acc.offboard_member(s, org.id, A, C) == 1
        assert await acc.verify_api_key(s, mine) is None
        assert await acc.verify_api_key(s, theirs) is not None
        assert await acc.membership(s, org.id, C) is None
        with pytest.raises(ForbiddenError):
            await acc.offboard_member(s, org.id, B, A)
    assert seen == [(org.id, C)]


async def test_org_settings_are_typed_audited_and_have_a_history(db, acc):
    from tsp.accounts import OrgSettings, SettingError

    settings = OrgSettings(acc)
    settings.register("digest.hour", int, default=8, description="hour")
    settings.register("brand.name", str, default="")
    org = await _team(db, acc)
    with pytest.raises(ValueError):
        settings.register("digest.hour", int, default=1)
    with pytest.raises(ValueError):
        settings.register("bad", int, default="x")
    async with db.session() as s:
        assert await settings.get(s, org.id, "digest.hour") == 8
        assert await settings.set(s, org.id, A, "digest.hour", 6) == 6
        assert await settings.set(s, org.id, A, "digest.hour", "9") == 9  # coerced by the type
        await settings.set(s, org.id, A, "digest.hour", 9)  # same value: no new history
        with pytest.raises(SettingError):
            await settings.set(s, org.id, A, "digest.hour", "late")
        with pytest.raises(SettingError):
            await settings.set(s, org.id, A, "nope", 1)
        with pytest.raises(SettingError):
            await settings.set(s, org.id, A, "brand.name", None)
        with pytest.raises(ForbiddenError):
            await settings.set(s, org.id, B, "digest.hour", 1)  # members cannot
        assert await settings.all(s, org.id) == {"brand.name": "", "digest.hour": 9}
        hist = await settings.history(s, org.id, A, "digest.hour")
        assert [(h.before, h.after) for h in hist] == [(6, 9), (None, 6)]
        await settings.reset(s, org.id, A, "digest.hour")
        assert await settings.get(s, org.id, "digest.hour") == 8
        assert (await settings.history(s, org.id, A, "digest.hour"))[0].after is None
        actions = (await s.execute(select(AuditLog.action))).scalars().all()
    assert "org.setting_changed" in actions and "org.setting_reset" in actions


async def test_org_settings_are_private_to_their_organization(db, acc):
    from tsp.accounts import OrgSettings

    settings = OrgSettings(acc)
    settings.register("brand.name", str, default="")
    org = await _team(db, acc)
    async with db.session() as s:
        await settings.set(s, org.id, A, "brand.name", "Acme")
    async with db.session() as s:
        other = await acc.create_org(s, A, "Other")
        assert await settings.get(s, other.id, "brand.name") == ""


def _roles(acc):
    from tsp.accounts import Roles

    roles = Roles(acc)
    roles.register("posts.read", "member")
    roles.register("posts.publish", "admin")
    roles.register("billing.manage", "owner")
    return roles


async def test_authorisation_matrix_for_base_roles_and_custom_roles(db, acc):
    roles = _roles(acc)
    org = await _team(db, acc)  # A owner, B member, C admin
    async with db.session() as s:
        await roles.save(s, org.id, A, "Publisher", ["posts.publish"])
        await roles.save(s, org.id, A, "readonly", ["posts.read"])
        await acc.ensure_user(s, "sub-d", email="d@example.com", email_verified=True)
        _, tok = await acc.invite(s, org.id, A, "d@example.com")
        await acc.accept_invite(s, tok, "sub-d", "d@example.com")
        await roles.assign(s, org.id, A, B, "publisher")  # a member who may publish but not read
        await roles.assign(s, org.id, A, C, "readonly")  # an admin held to reading
        perms = {"posts.read", "posts.publish", "billing.manage"}
        matrix = {
            A: perms,  # owners hold everything
            B: {"posts.publish"},  # custom role replaces the base role's permissions
            C: {"posts.read"},
            "sub-d": {"posts.read"},  # plain member
        }
        for sub, expected in matrix.items():
            for p in sorted(perms):
                assert await roles.can(s, org.id, sub, p) == (p in expected), (sub, p)
        with pytest.raises(ForbiddenError):
            await roles.require(s, org.id, B, "posts.read")
        await roles.require(s, org.id, B, "posts.publish")
        await roles.assign(s, org.id, A, C, None)  # back to the base role
        assert await roles.can(s, org.id, C, "posts.publish")
        assert not await roles.can(s, org.id, C, "billing.manage")


async def test_role_management_rules(db, acc):
    from tsp.accounts import RoleError

    roles = _roles(acc)
    org = await _team(db, acc)  # A owner, B member, C admin
    async with db.session() as s:
        with pytest.raises(ForbiddenError):
            await roles.save(s, org.id, B, "x", [])
        with pytest.raises(RoleError):
            await roles.save(s, org.id, A, "x", ["nope"])
        with pytest.raises(RoleError):
            await roles.save(s, org.id, A, "Bad/Name", [])
        await roles.save(s, org.id, C, "reader", ["posts.read"])
        await roles.save(s, org.id, C, "reader", ["posts.read", "posts.publish"])  # replace
        assert [r.permissions for r in await roles.list_roles(s, org.id, A)] == [
            ["posts.publish", "posts.read"]
        ]
        with pytest.raises(OwnershipError):
            await roles.assign(s, org.id, A, A, "reader")  # owners hold every permission
        with pytest.raises(ForbiddenError):
            await roles.assign(s, org.id, C, C, "reader")  # an admin cannot change an admin
        with pytest.raises(NotFoundError):
            await roles.assign(s, org.id, A, B, "missing")
        with pytest.raises(NotFoundError):
            await roles.assign(s, org.id, A, "nobody", "reader")
        await roles.assign(s, org.id, C, B, "reader")
        with pytest.raises(RoleError, match="still holds"):
            await roles.delete(s, org.id, A, "reader")
        await roles.assign(s, org.id, C, B, None)
        await roles.delete(s, org.id, A, "reader")
        actions = (await s.execute(select(AuditLog.action))).scalars().all()
    assert {"org.role_saved", "org.role_assigned", "org.role_deleted"} <= set(actions)


async def test_suspended_members_hold_no_permissions_and_roles_are_private(db, acc):
    roles = _roles(acc)
    org = await _team(db, acc)
    async with db.session() as s:
        await roles.save(s, org.id, A, "reader", ["posts.read"])
        assert await roles.can(s, org.id, B, "posts.read")
        await acc.suspend_member(s, org.id, A, B)
        m = await acc.membership(s, org.id, B)
        assert await roles.held(s, m) == set()
        other = await acc.create_org(s, A, "Other")
        assert await roles.list_roles(s, other.id, A) == []
