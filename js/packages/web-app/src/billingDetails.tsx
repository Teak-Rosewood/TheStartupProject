import { useEffect, useState, type FormEvent } from "react";
import type { AccountApi, Billing, BillingProfileIn } from "./account";
import { useI18n } from "./i18n";
import { english, type I18n } from "./i18n/translate";

/** Billing details and cancelling are owner and admin actions in the API. */
export const canManageBilling = (role: string) => role === "owner" || role === "admin";

/** Statuses where a subscription is live and can still be set to end. "pending" is a renewal that
 * failed and is in its grace days; another plan can't be chosen until it is cancelled. */
const LIVE = new Set(["active", "authenticated", "pending"]);

/** True while there is a live subscription that has not been set to end yet. */
export const canCancel = (b: Billing | null | undefined) =>
  !!b && !!b.subscription_status && LIVE.has(b.subscription_status) && !b.cancel_at_period_end;

/** "Your plan stays until 31 Dec 2026 and won't renew." or a dateless form when the API gives no date. */
export function endingNote(validUntil: string | null | undefined, { t, date }: I18n = english) {
  if (!validUntil) return t("billingDetails.wontRenew");
  return t("billingDetails.staysUntil", { date: date(validUntil) });
}

const EMPTY: BillingProfileIn = { legal_name: "", email: "", address: "", gstin: "", country: "IN", city: "", pincode: "" };

/**
 * The name, email, address and GSTIN printed on GST invoices. GST e-invoices also need the city
 * and PIN code. The API checks the GSTIN and works out the state from it, so its error message is
 * shown as it comes.
 */
export function BillingDetails({ api, orgId }: { api: AccountApi; orgId: string }) {
  const [form, setForm] = useState<BillingProfileIn>(EMPTY);
  const [msg, setMsg] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const { t } = useI18n();

  useEffect(() => {
    let live = true;
    api
      .billingProfile(orgId)
      .then((p) => {
        if (live && p) setForm({ legal_name: p.legal_name, email: p.email, address: p.address, gstin: p.gstin ?? "", country: p.country, city: p.city ?? "", pincode: p.pincode ?? "" });
      })
      .catch((e: Error) => live && setMsg(e.message));
    return () => {
      live = false;
    };
  }, [api, orgId]);

  const set = (k: keyof BillingProfileIn) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setMsg(null);
    setSaving(true);
    try {
      const gstin = form.gstin?.trim() ? form.gstin.trim().toUpperCase() : null;
      const city = form.city?.trim() || null;
      const pincode = form.pincode?.trim() || null;
      const r = await api.saveBillingProfile(orgId, { ...form, gstin, city, pincode, country: (form.country ?? "IN").toUpperCase() });
      setForm({ ...form, gstin: r.gstin ?? "" });
      setMsg(t("billingDetails.saved"));
    } catch (err) {
      setMsg((err as Error).message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={save} aria-label={t("billingDetails.title")}>
      <h2>{t("billingDetails.title")}</h2>
      <label>{t("billingDetails.legalName")} <input value={form.legal_name} onChange={set("legal_name")} required minLength={2} maxLength={200} /></label>
      <label>{t("billingDetails.email")} <input type="email" value={form.email} onChange={set("email")} required maxLength={200} /></label>
      <label>{t("billingDetails.address")} <textarea value={form.address} onChange={set("address")} required minLength={5} maxLength={500} /></label>
      <label>{t("billingDetails.city")} <input value={form.city ?? ""} onChange={set("city")} maxLength={50} /></label>
      <label>{t("billingDetails.pincode")} <input value={form.pincode ?? ""} onChange={set("pincode")} maxLength={12} /></label>
      <label>{t("billingDetails.gstin")} <input value={form.gstin ?? ""} onChange={set("gstin")} maxLength={15} /></label>
      <label>{t("billingDetails.country")} <input value={form.country ?? "IN"} onChange={set("country")} required minLength={2} maxLength={2} /></label>
      <button disabled={saving}>{t("billingDetails.save")}</button>
      {msg && <p role="status">{msg}</p>}
    </form>
  );
}

/** Ends a live subscription at the close of the paid period, after a confirm. */
export function CancelPlan({ api, orgId, billing, onDone }: { api: AccountApi; orgId: string; billing: Billing | null | undefined; onDone: () => void }) {
  const [msg, setMsg] = useState<string | null>(null);
  const i18n = useI18n();
  const { t } = i18n;
  if (billing?.cancel_at_period_end) return <p role="note">{endingNote(billing.valid_until, i18n)}</p>;
  if (!canCancel(billing)) return null;
  const cancel = async () => {
    if (!window.confirm(t("billingDetails.confirmCancel"))) return;
    setMsg(null);
    try {
      await api.cancelSubscription(orgId);
      setMsg(endingNote(billing?.valid_until, i18n));
      onDone();
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  return (
    <p>
      <button onClick={cancel}>{t("billingDetails.cancel")}</button>
      {msg && <span role="status"> {msg}</span>}
    </p>
  );
}
