import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { unwrap, type ApiClient, type Schemas } from "@tsp/api-client";
import { useSession } from "./session";
import { useI18n } from "./i18n";

export type Member = Schemas["MemberOut"];
export type PendingInvite = Schemas["PendingInviteOut"];
export type InviteRole = "member" | "admin";
export type Role = "owner" | "admin" | "member";

/** Owners and admins invite and remove people; the API checks this again. */
export const canManageMembers = (role: string) => role === "owner" || role === "admin";

/**
 * The roles this person may pick for someone else's row: owners can make or change owners,
 * admins only move people between member and admin. An empty list means no picker.
 */
export function roleChoices(myRole: string, theirRole: string): Role[] {
  if (myRole === "owner") return ["owner", "admin", "member"];
  if (myRole === "admin" && theirRole !== "owner") return ["admin", "member"];
  return [];
}

/** The link an invite email carries, for an inviter to copy when the email doesn't arrive. */
export const inviteLink = (origin: string, token: string) => `${origin}/app/invite?token=${encodeURIComponent(token)}`;

export function membersApi(client: ApiClient, orgId: string) {
  const org = { params: { path: { org_id: orgId } } };
  return {
    list: () => unwrap(client.GET("/api/orgs/{org_id}/members", org)),
    invite: (email: string, role: InviteRole) =>
      unwrap(client.POST("/api/orgs/{org_id}/invites", { ...org, body: { email, role } })),
    pending: () => unwrap(client.GET("/api/orgs/{org_id}/invites", org)),
    revoke: (inviteId: string) =>
      unwrap(
        client.DELETE("/api/orgs/{org_id}/invites/{invite_id}", { params: { path: { org_id: orgId, invite_id: inviteId } } }),
      ),
    setRole: (sub: string, role: Role) =>
      unwrap(client.PATCH("/api/orgs/{org_id}/members/{sub}", { params: { path: { org_id: orgId, sub } }, body: { role } })),
    remove: (sub: string) =>
      unwrap(client.DELETE("/api/orgs/{org_id}/members/{sub}", { params: { path: { org_id: orgId, sub } } })),
  };
}

export function Members() {
  const { orgId = "" } = useParams();
  const { me, client } = useSession();
  const { t, label, date } = useI18n();
  const org = me.organizations.find((o) => o.id === orgId);
  const api = membersApi(client, orgId);
  const [members, setMembers] = useState<Member[] | null>(null);
  const [pending, setPending] = useState<PendingInvite[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<InviteRole>("member");
  const [sent, setSent] = useState<{ email: string; link: string } | null>(null);

  const manage = !!org && canManageMembers(org.role);
  const load = useCallback(() => {
    api.list().then(setMembers, (e) => setErr((e as Error).message));
    if (manage) api.pending().then(setPending, (e) => setErr((e as Error).message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, orgId, manage]);
  useEffect(load, [load]);

  if (!org) return <p>{t("common.orgNotFound")}</p>;

  const invite = async (e: FormEvent) => {
    e.preventDefault();
    setErr(null);
    setSent(null);
    try {
      const inv = await api.invite(email.trim(), role);
      setSent({ email: inv.email, link: inviteLink(window.location.origin, inv.token) });
      setEmail("");
      load();
    } catch (x) {
      setErr((x as Error).message);
    }
  };

  const remove = async (m: Member) => {
    if (!window.confirm(t("members.removeConfirm", { who: m.email ?? m.name ?? t("members.thisPerson"), org: org.name }))) return;
    setErr(null);
    try {
      await api.remove(m.sub);
      load();
    } catch (x) {
      setErr((x as Error).message);
    }
  };

  const revoke = async (i: PendingInvite) => {
    if (!window.confirm(t("members.revokeConfirm", { email: i.email }))) return;
    setErr(null);
    try {
      await api.revoke(i.id);
      load();
    } catch (x) {
      setErr((x as Error).message);
    }
  };

  const changeRole = async (m: Member, role: Role) => {
    if (role === m.role) return;
    setErr(null);
    try {
      await api.setRole(m.sub, role);
      load();
    } catch (x) {
      setErr((x as Error).message);
      load();
    }
  };

  return (
    <section>
      <h1>{t("members.title", { org: org.name })}</h1>
      <p>
        <Link to={`/orgs/${orgId}`}>{t("common.backTo", { name: org.name })}</Link>
      </p>
      {err && <p role="alert">{err}</p>}
      <ul>
        {members?.map((m) => (
          <li key={m.sub}>
            {m.name ? `${m.name} · ` : ""}
            {m.email ?? t("members.noEmail")}{" "}
            {m.sub !== me.sub && roleChoices(org.role, m.role).length > 0 ? (
              <select
                aria-label={t("members.roleFor", { name: m.email ?? m.name ?? m.sub })}
                value={m.role}
                onChange={(e) => changeRole(m, e.target.value as Role)}
              >
                {roleChoices(org.role, m.role).map((r) => (
                  <option key={r} value={r}>
                    {t(`roleTitle.${r}`)}
                  </option>
                ))}
              </select>
            ) : (
              <small>({label("role", m.role)})</small>
            )}
            {m.sub === me.sub && ` · ${t("members.you")}`}
            {manage && m.sub !== me.sub && m.role !== "owner" && (
              <>
                {" "}
                <button onClick={() => remove(m)}>{t("common.remove")}</button>
              </>
            )}
          </li>
        ))}
      </ul>
      {manage && pending && pending.length > 0 && (
        <>
          <h2>{t("members.waiting")}</h2>
          <ul>
            {pending.map((i) => (
              <li key={i.id}>
                {i.email} <small>({label("role", i.role)})</small> · {t("members.inviteUntil", { date: date(i.expires_at) })}{" "}
                <button onClick={() => revoke(i)}>{t("members.revoke")}</button>
              </li>
            ))}
          </ul>
        </>
      )}
      {manage && (
        <form onSubmit={invite}>
          <h2>{t("members.invite")}</h2>
          <label>
            {t("members.email")} <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required maxLength={254} />
          </label>{" "}
          <label>
            {t("members.role")}{" "}
            <select value={role} onChange={(e) => setRole(e.target.value as InviteRole)}>
              <option value="member">{t("roleTitle.member")}</option>
              <option value="admin">{t("roleTitle.admin")}</option>
            </select>
          </label>{" "}
          <button>{t("members.send")}</button>
        </form>
      )}
      {sent && (
        <p role="status">
          {t("members.sent", { email: sent.email })}{" "}
          <input readOnly value={sent.link} aria-label={t("members.inviteLink")} size={60} onFocus={(e) => e.target.select()} />
        </p>
      )}
    </section>
  );
}

/** Opened from an invite email (/app/invite?token=…): accepts after sign-in and opens the organization. */
export function AcceptInvite() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const { client, reload } = useSession();
  const { t } = useI18n();
  const nav = useNavigate();
  const [err, setErr] = useState<string | null>(null);
  const started = useRef(false);

  useEffect(() => {
    if (!token || started.current) return;
    started.current = true;
    unwrap(client.POST("/api/invites/accept", { body: { token } })).then(
      async ({ org_id }) => {
        await reload();
        nav(`/orgs/${org_id}`, { replace: true });
      },
      (e) => setErr((e as Error).message),
    );
  }, [token, client, reload, nav]);

  if (!token) return <p role="alert">{t("invite.incomplete")}</p>;
  if (err)
    return (
      <section>
        <p role="alert">{t("invite.failed", { error: err })}</p>
        <p>
          {t("invite.rules")} <Link to="/">{t("common.yourOrganizations")}</Link>
        </p>
      </section>
    );
  return <p>{t("invite.accepting")}</p>;
}
