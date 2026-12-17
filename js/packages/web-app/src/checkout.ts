import type { Checkout } from "./account";

declare global {
  interface Window {
    Razorpay?: new (opts: Record<string, unknown>) => { open(): void };
  }
}

function loadScript(src: string): Promise<void> {
  return new Promise((resolve, reject) => {
    if (window.Razorpay) return resolve();
    const el = document.createElement("script");
    el.src = src;
    el.onload = () => resolve();
    el.onerror = () => reject(new Error("could not load the payment form"));
    document.head.appendChild(el);
  });
}

export interface RazorpayResult {
  razorpay_payment_id: string;
  razorpay_signature: string;
  razorpay_order_id?: string;
  razorpay_subscription_id?: string;
}

/** Opens Razorpay Checkout. Resolves with the signed callback, or null when the customer closes the form.
 *  The callback only updates the screen; access is granted when the verified webhook arrives. */
export async function openRazorpay(co: Checkout, scriptUrl: string): Promise<RazorpayResult | null> {
  if (co.provider !== "razorpay") throw new Error(`${co.provider} checkout is not supported in this app yet`);
  await loadScript(scriptUrl);
  return new Promise((resolve) => {
    const rzp = new window.Razorpay!({
      ...co.checkout,
      handler: (r: RazorpayResult) => resolve(r),
      modal: { ondismiss: () => resolve(null) },
    });
    rzp.open();
  });
}

/** Which organization a hosted checkout was for, kept in this tab so the return page can go back to it. */
export const CHECKOUT_ORG_KEY = "tsp:checkout-org";

/** Sends the buyer to Stripe's hosted Checkout. The plan changes when the verified webhook arrives. */
export function startStripeCheckout(co: Checkout, orgId: string, go: (url: string) => void = (u) => window.location.assign(u)) {
  const url = (co.checkout as { url?: unknown }).url;
  if (co.provider !== "stripe" || typeof url !== "string" || !url.startsWith("https://"))
    throw new Error("the payment page address is missing");
  try {
    sessionStorage.setItem(CHECKOUT_ORG_KEY, orgId);
  } catch {
    // the return page then opens the organization list instead
  }
  go(url);
}

/** The organization a hosted checkout was started for, once; null when this tab didn't start one. */
export function takeCheckoutOrg(): string | null {
  try {
    const org = sessionStorage.getItem(CHECKOUT_ORG_KEY);
    sessionStorage.removeItem(CHECKOUT_ORG_KEY);
    return org;
  } catch {
    return null;
  }
}
