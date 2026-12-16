import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { unwrap, type ApiClient, type Schemas } from "@tsp/api-client";
import { useSession } from "./session";

export type Member = Schemas["MemberOut"];
export type InviteRole = "member" | "admin";

/** Owners and admins invite and remove people; the API checks this again. */
export const canManageMembers = (role: string) => role === "owner" || role === "admin";

/** The link an invite email carries, for an inviter to copy when the email doesn't arrive. */
export const inviteLink = (origin: string, token: string) => `${origin}/app/invite?token=${encodeURIComponent(token)}`;

export function membersApi(client: ApiClient, orgId: string) {
  const org = { params: { path: { org_id: orgId } } };
  return {
    list: () => unwrap(client.GET("/api/orgs/{org_id}/members", org)),
    invite: (email: string, role: InviteRole) =>
      unwrap(client.POST("/api/orgs/{org_id}/invites", { ...org, body: { email, role } })),
    remove: (sub: string) =>
      unwrap(client.DELETE("/api/orgs/{org_id}/members/{sub}", { params: { path: { org_id: orgId, sub } } })),
  };
}

export function Members() {
  const { orgId = "" } = useParams();
  const { me, client } = useSession();
  const org = me.organizations.find((o) => o.id === orgId);
  const api = membersApi(client, orgId);
  const [members, setMembers] = useState<Member[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<InviteRole>("member");
  const [sent, setSent] = useState<{ email: string; link: string } | null>(null);

  const load = useCallback(() => {
    api.list().then(setMembers, (e) => setErr((e as Error).message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, orgId]);
  useEffect(load, [load]);

  if (!org) return <p>Organization not found.</p>;
  const manage = canManageMembers(org.role);

  const invite = async (e: FormEvent) => {
    e.preventDefault();
    setErr(null);
    setSent(null);
    try {
      const inv = await api.invite(email.trim(), role);
      setSent({ email: inv.email, link: inviteLink(window.location.origin, inv.token) });
      setEmail("");
    } catch (x) {
      setErr((x as Error).message);
    }
  };

  const remove = async (m: Member) => {
    if (!window.confirm(`Remove ${m.email ?? m.name ?? "this person"} from ${org.name}?`)) return;
    setErr(null);
    try {
      await api.remove(m.sub);
      load();
    } catch (x) {
      setErr((x as Error).message);
    }
  };

  return (
    <section>
      <h1>Members of {org.name}</h1>
      <p>
        <Link to={`/orgs/${orgId}`}>Back to {org.name}</Link>
      </p>
      {err && <p role="alert">{err}</p>}
      <ul>
        {members?.map((m) => (
          <li key={m.sub}>
            {m.name ? `${m.name} · ` : ""}
            {m.email ?? "no email"} <small>({m.role})</small>
            {m.sub === me.sub && " · you"}
            {manage && m.sub !== me.sub && m.role !== "owner" && (
              <>
                {" "}
                <button onClick={() => remove(m)}>Remove</button>
              </>
            )}
          </li>
        ))}
      </ul>
      {manage && (
        <form onSubmit={invite}>
          <h2>Invite someone</h2>
          <label>
            Email <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required maxLength={254} />
          </label>{" "}
          <label>
            Role{" "}
            <select value={role} onChange={(e) => setRole(e.target.value as InviteRole)}>
              <option value="member">Member</option>
              <option value="admin">Admin</option>
            </select>
          </label>{" "}
          <button>Send invite</button>
        </form>
      )}
      {sent && (
        <p role="status">
          We emailed an invite to {sent.email}. It works for 7 days. If it doesn't arrive, send them this link, which is
          shown only now: <input readOnly value={sent.link} aria-label="Invite link" size={60} onFocus={(e) => e.target.select()} />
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

  if (!token) return <p role="alert">This invite link is incomplete. Ask for a new invite.</p>;
  if (err)
    return (
      <section>
        <p role="alert">We couldn't accept this invite: {err}</p>
        <p>
          Invites work for 7 days, once, for the email address they were sent to. <Link to="/">Your organizations</Link>
        </p>
      </section>
    );
  return <p>Accepting your invite…</p>;
}
