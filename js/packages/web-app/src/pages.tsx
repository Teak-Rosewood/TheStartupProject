import { useEffect, useState, type FormEvent } from "react";
import { Link, useLocation, useParams } from "react-router-dom";
import type { ApiKey, Billing, ConsentStatus, Invoice, Plan } from "./account";
import { openRazorpay, startStripeCheckout } from "./checkout";
import { useSession } from "./session";
import { canSeeUsage } from "./usage";
import { canSeeSso } from "./sso";
import { canManageWebhooks } from "./webhooks";
import { canSeeOnboarding, Onboarding } from "./onboarding";
import { BillingDetails, CancelPlan, canManageBilling } from "./billingDetails";
import { referralLink } from "./attribution";
import { canReviewTakes } from "./takes";

const money = (minor: number, cur: string) =>
  new Intl.NumberFormat(undefined, { style: "currency", currency: cur }).format(minor / 100);

function useLoad<T>(fn: () => Promise<T>, deps: unknown[]): [T | undefined, string | null, () => void] {
  const [data, setData] = useState<T>();
  const [err, setErr] = useState<string | null>(null);
  const [n, setN] = useState(0);
  useEffect(() => {
    fn().then(setData, (e) => setErr(String(e.message ?? e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, n]);
  return [data, err, () => setN((x) => x + 1)];
}

export function Orgs() {
  const { me, api, reload } = useSession();
  const [name, setName] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const create = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await api.createOrg(name);
      setName("");
      await reload();
    } catch (x) {
      setErr((x as Error).message);
    }
  };
  return (
    <section>
      <h1>Organizations</h1>
      <ul>
        {me.organizations.map((o) => (
          <li key={o.id}>
            <Link to={`/orgs/${o.id}`}>{o.name}</Link> <small>({o.role})</small>
          </li>
        ))}
      </ul>
      <form onSubmit={create}>
        <label>
          New organization <input value={name} onChange={(e) => setName(e.target.value)} required maxLength={80} />
        </label>
        <button>Create</button>
      </form>
      {err && <p role="alert">{err}</p>}
    </section>
  );
}

export function Org() {
  const { orgId = "" } = useParams();
  const { me, client } = useSession();
  const org = me.organizations.find((o) => o.id === orgId);
  if (!org) return <p>Organization not found.</p>;
  return (
    <section>
      <h1>{org.name}</h1>
      {canSeeOnboarding(org.role) && <Onboarding client={client} orgId={orgId} />}
      <ul>
        <li><Link to={`/orgs/${orgId}/members`}>Members</Link></li>
        <li><Link to={`/orgs/${orgId}/stories`}>Stories</Link></li>
        <li><Link to={`/orgs/${orgId}/review`}>Review queue</Link></li>
        {canReviewTakes(org.role) && <li><Link to={`/orgs/${orgId}/takes`}>Readers' takes</Link></li>}
        <li><Link to={`/orgs/${orgId}/billing`}>Billing and invoices</Link></li>
        <li><Link to={`/orgs/${orgId}/keys`}>API keys</Link></li>
        <li><Link to={`/orgs/${orgId}/search`}>Search collections</Link></li>
        <li><Link to={`/orgs/${orgId}/crawl`}>Website crawling</Link></li>
        <li><Link to={`/orgs/${orgId}/files`}>Files</Link></li>
        {canSeeUsage(org.role) && <li><Link to={`/orgs/${orgId}/usage`}>AI usage</Link></li>}
        {canManageWebhooks(org.role) && <li><Link to={`/orgs/${orgId}/webhooks`}>Webhooks</Link></li>}
        {canSeeSso(org.role) && <li><Link to={`/orgs/${orgId}/sso`}>Single sign-on</Link></li>}
      </ul>
    </section>
  );
}

export function BillingPage() {
  const { orgId = "" } = useParams();
  const { api, cfg, me } = useSession();
  const role = me.organizations.find((o) => o.id === orgId)?.role ?? "";
  const [plans] = useLoad<Plan[]>(() => api.plans(), []);
  const [billing, err, refresh] = useLoad<Billing>(() => api.billing(orgId), [orgId]);
  const [invoices] = useLoad<Invoice[]>(() => api.invoices(orgId), [orgId]);
  const notice = (useLocation().state as { notice?: string } | null)?.notice ?? null;
  const [msg, setMsg] = useState<string | null>(notice);
  useEffect(() => {
    // back from a hosted checkout: the webhook may land a moment later
    if (notice) setTimeout(refresh, 4000);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [notice]);

  const buy = async (code: string) => {
    setMsg(null);
    try {
      const co = await api.checkout(orgId, code);
      if (co.provider === "stripe") return startStripeCheckout(co, orgId);
      const r = await openRazorpay(co, cfg.razorpayScript);
      if (!r) return;
      const { verified } = await api.confirm(orgId, {
        payment_id: r.razorpay_payment_id,
        signature: r.razorpay_signature,
        order_id: r.razorpay_order_id,
        subscription_id: r.razorpay_subscription_id,
      });
      setMsg(verified ? "Payment received. Your plan updates in a few seconds." : "We could not verify that payment.");
      setTimeout(refresh, 4000);
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  /** The API answers with a short-lived signed link to the PDF, which opens without the bearer token. */
  const pdf = async (id: string) => {
    setMsg(null);
    try {
      const url = await api.invoicePdfUrl(orgId, id);
      if (!url) return setMsg("That invoice's PDF is not ready yet. Try again in a minute.");
      Object.assign(document.createElement("a"), { href: url, target: "_blank", rel: "noopener" }).click();
    } catch (e) {
      setMsg((e as Error).message);
    }
  };

  return (
    <section>
      <h1>Billing</h1>
      {err && <p role="alert">{err}</p>}
      {billing && (
        <p>
          Plan: <strong>{billing.plan ?? "free"}</strong> · credits: {billing.credits}
          {billing.subscription_status && <> · {billing.subscription_status}</>}
        </p>
      )}
      {canManageBilling(role) && <CancelPlan api={api} orgId={orgId} billing={billing} onDone={refresh} />}
      <h2>Plans</h2>
      <ul>
        {plans?.map((p) => (
          <li key={p.code}>
            {p.name}: {money(p.amount, p.currency)}
            {p.interval ? ` / ${p.interval}` : ""}{" "}
            <button onClick={() => buy(p.code)} disabled={billing?.plan === p.code}>
              {billing?.plan === p.code ? "Current plan" : "Choose"}
            </button>
          </li>
        ))}
      </ul>
      {msg && <p role="status">{msg}</p>}
      <h2>Invoices</h2>
      <ul>
        {invoices?.map((i) => (
          <li key={i.id}>
            {i.number} · {money(i.total, i.currency)} · {new Date(i.issued_at).toLocaleDateString()}{" "}
            <button onClick={() => pdf(i.id)}>PDF</button>
          </li>
        ))}
      </ul>
      {canManageBilling(role) && <BillingDetails api={api} orgId={orgId} />}
    </section>
  );
}

export function Keys() {
  const { orgId = "" } = useParams();
  const { api } = useSession();
  const [keys, err, refresh] = useLoad<ApiKey[]>(() => api.apiKeys(orgId), [orgId]);
  const [name, setName] = useState("");
  const [fresh, setFresh] = useState<string | null>(null);
  const create = async (e: FormEvent) => {
    e.preventDefault();
    const r = await api.createKey(orgId, name, ["chat"]);
    setFresh(r.key);
    setName("");
    refresh();
  };
  return (
    <section>
      <h1>API keys</h1>
      {err && <p role="alert">{err}</p>}
      {fresh && (
        <p role="status">
          Copy this key now; it is not shown again: <code>{fresh}</code>
        </p>
      )}
      <ul>
        {keys?.filter((k) => !k.revoked_at).map((k) => (
          <li key={k.id}>
            {k.name} <code>{k.prefix}…</code>{" "}
            <button onClick={async () => { await api.revokeKey(orgId, k.id); refresh(); }}>Revoke</button>
          </li>
        ))}
      </ul>
      <form onSubmit={create}>
        <label>Name <input value={name} onChange={(e) => setName(e.target.value)} required /></label>
        <button>Create key</button>
      </form>
    </section>
  );
}

export function Settings() {
  const { api, me } = useSession();
  const [consent, , refreshConsent] = useLoad<ConsentStatus>(() => api.consents(), []);
  const [prefs, , refreshPrefs] = useLoad(() => api.emailPrefs(), []);
  const [del, , refreshDel] = useLoad(() => api.deletionStatus(), []);
  const [referral] = useLoad(() => api.referral(), []);
  const [exportUrl, setExportUrl] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const run = (fn: () => Promise<unknown>) => async () => {
    setErr(null);
    try { await fn(); } catch (e) { setErr((e as Error).message); }
  };
  return (
    <section>
      <h1>Settings</h1>
      <p>Signed in as {me.email}</p>
      {err && <p role="alert">{err}</p>}

      <h2>Legal documents</h2>
      {consent?.up_to_date ? (
        <p>You have accepted the current terms and privacy policy.</p>
      ) : (
        <>
          <ul>{consent?.required.map((d) => <li key={d.id}><a href={d.url}>{d.id}</a> (version {d.version})</li>)}</ul>
          <button onClick={run(async () => {
            await api.acceptConsents(Object.fromEntries(consent!.required.map((d) => [d.id, d.version])));
            refreshConsent();
          })}>I have read and accept</button>
        </>
      )}

      <h2>Email</h2>
      <label>
        <input type="checkbox" checked={prefs?.marketing ?? false}
          onChange={run(async () => { await api.setMarketing(!prefs?.marketing); refreshPrefs(); })} />{" "}
        Product news and offers (account and billing emails are always sent)
      </label>

      {referral && (
        <>
          <h2>Refer a friend</h2>
          <p>
            Share your link:{" "}
            <input readOnly value={referralLink(window.location.origin, referral.code)} aria-label="Your referral link" size={40}
              onFocus={(e) => e.target.select()} />
          </p>
          <p>
            {referral.referred === 0
              ? "Nobody has joined with it yet."
              : `${referral.referred} ${referral.referred === 1 ? "person has" : "people have"} joined with it.`}
          </p>
        </>
      )}

      <h2>Your data</h2>
      <button onClick={run(async () => setExportUrl((await api.requestExport()).url))}>Export my data</button>
      {exportUrl && <p><a href={exportUrl}>Download your export</a> (link expires in an hour)</p>}
      {del?.pending ? (
        <p>
          Your account is scheduled for deletion on {new Date(del.scheduled_for!).toLocaleDateString()}.{" "}
          <button onClick={run(async () => { await api.cancelDelete(); refreshDel(); })}>Cancel deletion</button>
        </p>
      ) : (
        <button onClick={run(async () => {
          if (confirm("Delete your account? Your data is erased after a 30 day grace period and you are signed out now.")) {
            await api.requestDelete();
            refreshDel();
          }
        })}>Delete my account</button>
      )}
    </section>
  );
}
