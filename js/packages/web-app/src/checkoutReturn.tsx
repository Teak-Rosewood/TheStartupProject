import { useEffect, useRef } from "react";
import { Link, useNavigate } from "react-router-dom";
import { takeCheckoutOrg } from "./checkout";

export const RETURN_NOTICES = {
  success: "Payment received. Your plan updates in a few seconds, once the payment provider confirms it.",
  cancelled: "Checkout was cancelled and nothing was charged.",
} as const;

/** Where Stripe Checkout sends the buyer back (/app/billing/success or /cancelled). */
export function CheckoutReturn({ status }: { status: keyof typeof RETURN_NOTICES }) {
  const nav = useNavigate();
  const org = useRef<string | null | undefined>(undefined);
  if (org.current === undefined) org.current = takeCheckoutOrg();

  useEffect(() => {
    if (org.current) nav(`/orgs/${org.current}/billing`, { replace: true, state: { notice: RETURN_NOTICES[status] } });
  }, [nav, status]);

  if (org.current) return <p>Taking you back to billing…</p>;
  return (
    <section>
      <p role="status">{RETURN_NOTICES[status]}</p>
      <p>
        <Link to="/">Your organizations</Link>
      </p>
    </section>
  );
}
