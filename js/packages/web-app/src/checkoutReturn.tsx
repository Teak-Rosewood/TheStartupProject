import { useEffect, useRef } from "react";
import { Link, useNavigate } from "react-router-dom";
import { takeCheckoutOrg } from "./checkout";
import { useI18n } from "./i18n";
import { en } from "./i18n/en";

export const RETURN_NOTICES = { success: en["checkout.success"], cancelled: en["checkout.cancelled"] } as const;

/** Where Stripe Checkout sends the buyer back (/app/billing/success or /cancelled). */
export function CheckoutReturn({ status }: { status: keyof typeof RETURN_NOTICES }) {
  const nav = useNavigate();
  const { t } = useI18n();
  const notice = t(`checkout.${status}`);
  const org = useRef<string | null | undefined>(undefined);
  if (org.current === undefined) org.current = takeCheckoutOrg();

  useEffect(() => {
    if (org.current) nav(`/orgs/${org.current}/billing`, { replace: true, state: { notice } });
  }, [nav, notice]);

  if (org.current) return <p>{t("checkout.takingBack")}</p>;
  return (
    <section>
      <p role="status">{notice}</p>
      <p>
        <Link to="/">{t("common.yourOrganizations")}</Link>
      </p>
    </section>
  );
}
