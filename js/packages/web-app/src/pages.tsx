import { useEffect, useState, type FormEvent } from "react";
import { Link, useLocation, useParams } from "react-router-dom";
import type { ApiKey, Billing, ConsentStatus, Invoice, Plan } from "./account";
import { openRazorpay, startStripeCheckout } from "./checkout";
import { useSession } from "./session";
import { canSeeUsage } from "./usage";
import { canSeeSso } from "./sso";
import { canManageWebhooks } from "./webhooks";
import { canSeeOnboarding, Onboarding } from "./onboarding";
import { BillingDetails, CancelPlan, canCancel, canManageBilling } from "./billingDetails";
import { referralLink } from "./attribution";
import { canReviewTakes } from "./takes";
import { LANGUAGE_NAMES, useI18n, rich, type Lang } from "./i18n";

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
  const { t, label } = useI18n();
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
      <h1>{t("orgs.title")}</h1>
      <ul>
        {me.organizations.map((o) => (
          <li key={o.id}>
            <Link to={`/orgs/${o.id}`}>{o.name}</Link> <small>({label("role", o.role)})</small>
          </li>
        ))}
      </ul>
      <form onSubmit={create}>
        <label>
          {t("orgs.new")} <input value={name} onChange={(e) => setName(e.target.value)} required maxLength={80} />
        </label>
        <button>{t("orgs.create")}</button>
      </form>
      {err && <p role="alert">{err}</p>}
    </section>
  );
}

export function Org() {
  const { orgId = "" } = useParams();
  const { me, client } = useSession();
  const { t } = useI18n();
  const org = me.organizations.find((o) => o.id === orgId);
  if (!org) return <p>{t("common.orgNotFound")}</p>;
  return (
    <section>
      <h1>{org.name}</h1>
      {canSeeOnboarding(org.role) && <Onboarding client={client} orgId={orgId} />}
      <ul>
        <li><Link to={`/orgs/${orgId}/members`}>{t("org.members")}</Link></li>
        <li><Link to={`/orgs/${orgId}/stories`}>{t("org.stories")}</Link></li>
        <li><Link to={`/orgs/${orgId}/review`}>{t("org.review")}</Link></li>
        {canReviewTakes(org.role) && <li><Link to={`/orgs/${orgId}/takes`}>{t("org.takes")}</Link></li>}
        <li><Link to={`/orgs/${orgId}/billing`}>{t("org.billing")}</Link></li>
        <li><Link to={`/orgs/${orgId}/keys`}>{t("org.keys")}</Link></li>
        <li><Link to={`/orgs/${orgId}/search`}>{t("org.search")}</Link></li>
        <li><Link to={`/orgs/${orgId}/crawl`}>{t("org.crawl")}</Link></li>
        <li><Link to={`/orgs/${orgId}/files`}>{t("org.files")}</Link></li>
        {canSeeUsage(org.role) && <li><Link to={`/orgs/${orgId}/usage`}>{t("org.usage")}</Link></li>}
        {canManageWebhooks(org.role) && <li><Link to={`/orgs/${orgId}/webhooks`}>{t("org.webhooks")}</Link></li>}
        {canSeeSso(org.role) && <li><Link to={`/orgs/${orgId}/sso`}>{t("org.sso")}</Link></li>}
      </ul>
    </section>
  );
}

export function BillingPage() {
  const { orgId = "" } = useParams();
  const { api, cfg, me } = useSession();
  const i18n = useI18n();
  const { t, label, date, money } = i18n;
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
      if (co.provider === "stripe") return startStripeCheckout(co, orgId, undefined, i18n);
      const r = await openRazorpay(co, cfg.razorpayScript, i18n);
      if (!r) return;
      const { verified } = await api.confirm(orgId, {
        payment_id: r.razorpay_payment_id,
        signature: r.razorpay_signature,
        order_id: r.razorpay_order_id,
        subscription_id: r.razorpay_subscription_id,
      });
      setMsg(verified ? t("billing.paid") : t("billing.unverified"));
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
      if (!url) return setMsg(t("billing.pdfNotReady"));
      Object.assign(document.createElement("a"), { href: url, target: "_blank", rel: "noopener" }).click();
    } catch (e) {
      setMsg((e as Error).message);
    }
  };

  return (
    <section>
      <h1>{t("billing.title")}</h1>
      {err && <p role="alert">{err}</p>}
      {billing && (
        <p>
          {rich(t("billing.planLine", { credits: billing.credits }), {
            plan: <strong>{billing.plan ?? t("billing.free")}</strong>,
          })}
          {billing.subscription_status && <> · {billing.subscription_status}</>}
        </p>
      )}
      {canManageBilling(role) && <CancelPlan api={api} orgId={orgId} billing={billing} onDone={refresh} />}
      <h2>{t("billing.plans")}</h2>
      {canManageBilling(role) && canCancel(billing) && <p>{t("billing.switchFirst")}</p>}
      <ul>
        {plans?.map((p) => (
          <li key={p.code}>
            {p.name}: {money(p.amount, p.currency)}
            {p.interval ? ` / ${label("interval", p.interval)}` : ""}{" "}
            <button onClick={() => buy(p.code)} disabled={billing?.plan === p.code}>
              {billing?.plan === p.code ? t("billing.current") : t("billing.choose")}
            </button>
          </li>
        ))}
      </ul>
      {msg && <p role="status">{msg}</p>}
      <h2>{t("billing.invoices")}</h2>
      <ul>
        {invoices?.map((i) => (
          <li key={i.id}>
            {i.number} · {money(i.total, i.currency)} · {date(i.issued_at)}{" "}
            <button onClick={() => pdf(i.id)}>{t("billing.pdf")}</button>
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
  const { t } = useI18n();
  const [keys, err, refresh] = useLoad<ApiKey[]>(() => api.apiKeys(orgId), [orgId]);
  const [name, setName] = useState("");
  const [fresh, setFresh] = useState<string | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const run = async (fn: () => Promise<void>) => {
    setFailed(null);
    try {
      await fn();
      refresh();
    } catch (e) {
      setFailed((e as Error).message);
    }
  };
  const create = async (e: FormEvent) => {
    e.preventDefault();
    await run(async () => {
      setFresh((await api.createKey(orgId, name, ["chat"])).key);
      setName("");
    });
  };
  return (
    <section>
      <h1>{t("keys.title")}</h1>
      {(failed ?? err) && <p role="alert">{failed ?? err}</p>}
      {fresh && (
        <p role="status">
          {t("keys.copyNow")} <code>{fresh}</code>
        </p>
      )}
      <ul>
        {keys?.filter((k) => !k.revoked_at).map((k) => (
          <li key={k.id}>
            {k.name} <code>{k.prefix}…</code>{" "}
            <button onClick={() => run(() => api.revokeKey(orgId, k.id))}>{t("keys.revoke")}</button>
          </li>
        ))}
      </ul>
      <form onSubmit={create}>
        <label>{t("keys.name")} <input value={name} onChange={(e) => setName(e.target.value)} required /></label>
        <button>{t("keys.create")}</button>
      </form>
    </section>
  );
}

export function Settings() {
  const { api, me, reload } = useSession();
  const { t, label, lang, date } = useI18n();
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
      <h1>{t("settings.title")}</h1>
      <p>{t("settings.signedInAs", { email: me.email ?? "" })}</p>
      {err && <p role="alert">{err}</p>}

      <h2>{t("settings.language")}</h2>
      <select
        aria-label={t("settings.language")}
        aria-describedby="language-help"
        value={lang}
        onChange={(e) => {
          const chosen = e.target.value;
          void run(async () => {
            await api.setLanguage(chosen);
            await reload();
          })();
        }}
      >
        {(Object.keys(LANGUAGE_NAMES) as Lang[]).map((l) => (
          <option key={l} value={l} lang={l}>
            {LANGUAGE_NAMES[l]}
          </option>
        ))}
      </select>
      <p>
        <small id="language-help">{t("settings.languageHelp")}</small>
      </p>

      <h2>{t("settings.legal")}</h2>
      {consent?.up_to_date ? (
        <p>{t("settings.accepted")}</p>
      ) : (
        <>
          <ul>{consent?.required.map((d) => <li key={d.id}><a href={d.url}>{label("legalDoc", d.id)}</a> {t("settings.version", { version: d.version })}</li>)}</ul>
          <button onClick={run(async () => {
            await api.acceptConsents(Object.fromEntries(consent!.required.map((d) => [d.id, d.version])));
            refreshConsent();
          })}>{t("settings.accept")}</button>
        </>
      )}

      <h2>{t("settings.email")}</h2>
      <label>
        <input type="checkbox" checked={prefs?.marketing ?? false}
          onChange={run(async () => { await api.setMarketing(!prefs?.marketing); refreshPrefs(); })} />{" "}
        {t("settings.marketing")}
      </label>

      {referral && (
        <>
          <h2>{t("settings.refer")}</h2>
          <p>
            {t("settings.shareLink")}{" "}
            <input readOnly value={referralLink(window.location.origin, referral.code)} aria-label={t("settings.referralLink")} size={40}
              onFocus={(e) => e.target.select()} />
          </p>
          <p>
            {referral.referred === 0
              ? t("settings.nobody")
              : t("settings.referred", { count: referral.referred })}
          </p>
        </>
      )}

      <h2>{t("settings.data")}</h2>
      <button onClick={run(async () => setExportUrl((await api.requestExport()).url))}>{t("settings.export")}</button>
      {exportUrl && <p><a href={exportUrl}>{t("settings.download")}</a> {t("settings.downloadExpires")}</p>}
      {del?.pending ? (
        <p>
          {t("settings.deletionScheduled", { date: date(del.scheduled_for!) })}{" "}
          <button onClick={run(async () => { await api.cancelDelete(); refreshDel(); })}>{t("settings.cancelDeletion")}</button>
        </p>
      ) : (
        <button onClick={run(async () => {
          if (confirm(t("settings.deleteConfirm"))) {
            await api.requestDelete();
            refreshDel();
          }
        })}>{t("settings.deleteAccount")}</button>
      )}
    </section>
  );
}
