import { useEffect, useState, type FormEvent } from "react";
import type { AccountApi, Billing, BillingProfileIn } from "./account";

/** Billing details and cancelling are owner and admin actions in the API. */
export const canManageBilling = (role: string) => role === "owner" || role === "admin";

/** Statuses where a subscription is live and can still be set to end. */
const LIVE = new Set(["active", "authenticated"]);

/** True while there is a live subscription that has not been set to end yet. */
export const canCancel = (b: Billing | null | undefined) =>
  !!b && !!b.subscription_status && LIVE.has(b.subscription_status) && !b.cancel_at_period_end;

/** "Your plan stays until 31 Dec 2026 and won't renew." or a dateless form when the API gives no date. */
export function endingNote(validUntil: string | null | undefined) {
  if (!validUntil) return "Your plan won't renew.";
  return `Your plan stays until ${new Date(validUntil).toLocaleDateString()} and won't renew.`;
}

const EMPTY: BillingProfileIn = { legal_name: "", email: "", address: "", gstin: "", country: "IN" };

/**
 * The name, email, address and GSTIN printed on GST invoices. The API checks the GSTIN and
 * works out the state from it, so its error message is shown as it comes.
 */
export function BillingDetails({ api, orgId }: { api: AccountApi; orgId: string }) {
  const [form, setForm] = useState<BillingProfileIn>(EMPTY);
  const [msg, setMsg] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let live = true;
    api
      .billingProfile(orgId)
      .then((p) => {
        if (live && p) setForm({ legal_name: p.legal_name, email: p.email, address: p.address, gstin: p.gstin ?? "", country: p.country });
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
      const r = await api.saveBillingProfile(orgId, { ...form, gstin, country: (form.country ?? "IN").toUpperCase() });
      setForm({ ...form, gstin: r.gstin ?? "" });
      setMsg("Billing details saved. New invoices use them.");
    } catch (err) {
      setMsg((err as Error).message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={save} aria-label="Billing details">
      <h2>Billing details</h2>
      <label>Legal name <input value={form.legal_name} onChange={set("legal_name")} required minLength={2} maxLength={200} /></label>
      <label>Billing email <input type="email" value={form.email} onChange={set("email")} required maxLength={200} /></label>
      <label>Address <textarea value={form.address} onChange={set("address")} required minLength={5} maxLength={500} /></label>
      <label>GSTIN (optional) <input value={form.gstin ?? ""} onChange={set("gstin")} maxLength={15} /></label>
      <label>Country <input value={form.country ?? "IN"} onChange={set("country")} required minLength={2} maxLength={2} /></label>
      <button disabled={saving}>Save billing details</button>
      {msg && <p role="status">{msg}</p>}
    </form>
  );
}

/** Ends a live subscription at the close of the paid period, after a confirm. */
export function CancelPlan({ api, orgId, billing, onDone }: { api: AccountApi; orgId: string; billing: Billing | null | undefined; onDone: () => void }) {
  const [msg, setMsg] = useState<string | null>(null);
  if (billing?.cancel_at_period_end) return <p role="note">{endingNote(billing.valid_until)}</p>;
  if (!canCancel(billing)) return null;
  const cancel = async () => {
    if (!window.confirm("Cancel the subscription? Your plan stays until the end of the paid period and then won't renew.")) return;
    setMsg(null);
    try {
      await api.cancelSubscription(orgId);
      setMsg(endingNote(billing?.valid_until));
      onDone();
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  return (
    <p>
      <button onClick={cancel}>Cancel subscription</button>
      {msg && <span role="status"> {msg}</span>}
    </p>
  );
}
