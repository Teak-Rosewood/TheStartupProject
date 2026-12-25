import type { UserManager } from "oidc-client-ts";
import { useEffect, useRef } from "react";
import { BrowserRouter, Link, Navigate, Route, Routes, useNavigate } from "react-router-dom";
import type { AppConfig } from "./config";
import { BillingPage, Keys, Org, Orgs, Settings } from "./pages";
import { SessionProvider, useSession } from "./session";
import { NewStory, StoryEditor } from "./editor";
import { ReviewQueue, ReviewStory, Stories } from "./stories";
import { CompareVersions } from "./compare";
import { DueReviews } from "./lifecycle";
import { ComplaintPage, ComplaintsDesk, ComplaintsReport } from "./complaints";
import { Windows } from "./windows";
import { Usage } from "./usage";
import { SingleSignOn } from "./sso";
import { CompanySignIn } from "./companySignIn";
import { apiClient } from "./client";
import { Webhooks } from "./webhooks";
import { Feedback } from "./feedback";
import { WhatsNew } from "./whatsNew";
import { AcceptInvite, Members } from "./members";
import { Crawl } from "./crawl";
import { Files } from "./files";
import { Search } from "./search";
import { Takes } from "./takes";
import { CheckoutReturn } from "./checkoutReturn";
import { Notifications } from "./notifications";
import { sendSignupAttribution } from "./attribution";
import { StatusLink } from "./status";
import { I18nProvider, pickLang, useI18n } from "./i18n";

export function Callback({ auth }: { auth: UserManager }) {
  const nav = useNavigate();
  const { t } = useI18n();
  // The sign-in state can be used once, and StrictMode runs the effect twice.
  const signingIn = useRef<ReturnType<UserManager["signinRedirectCallback"]>>(undefined);
  useEffect(() => {
    signingIn.current ??= auth.signinRedirectCallback();
    signingIn.current.then(
      (u) => nav(typeof u.state === "string" ? u.state : "/", { replace: true }),
      () => nav("/", { replace: true }),
    );
  }, [auth, nav]);
  return <p>{t("app.signingIn")}</p>;
}

function Shell() {
  const { cfg, me, signOut, client } = useSession();
  const { t } = useI18n();
  useEffect(() => {
    void sendSignupAttribution(client, me.sub);
  }, [client, me.sub]);
  return (
    <>
      <nav>
        <Link to="/">{t("app.organizations")}</Link> · <Link to="/settings">{t("app.settings")}</Link> · {me.email}{" "}
        <button onClick={signOut}>{t("app.signOut")}</button> <Notifications /> <WhatsNew /> <Feedback />
        {cfg.statusUrl && (
          <>
            {" "}
            · <StatusLink url={cfg.statusUrl} />
          </>
        )}
      </nav>
      <main>
        <Routes>
          <Route path="/" element={<Orgs />} />
          <Route path="/orgs/:orgId" element={<Org />} />
          <Route path="/orgs/:orgId/billing" element={<BillingPage />} />
          <Route path="/orgs/:orgId/keys" element={<Keys />} />
          <Route path="/orgs/:orgId/stories" element={<Stories />} />
          <Route path="/orgs/:orgId/stories/new" element={<NewStory />} />
          <Route path="/orgs/:orgId/stories/:itemId" element={<StoryEditor />} />
          <Route path="/orgs/:orgId/stories/:itemId/review" element={<ReviewStory />} />
          <Route path="/orgs/:orgId/stories/:itemId/compare" element={<CompareVersions />} />
          <Route path="/orgs/:orgId/review" element={<ReviewQueue />} />
          <Route path="/orgs/:orgId/review-due" element={<DueReviews />} />
          <Route path="/orgs/:orgId/complaints" element={<ComplaintsDesk />} />
          <Route path="/orgs/:orgId/complaints/report" element={<ComplaintsReport />} />
          <Route path="/orgs/:orgId/complaints/:complaintId" element={<ComplaintPage />} />
          <Route path="/orgs/:orgId/windows" element={<Windows />} />
          <Route path="/orgs/:orgId/webhooks" element={<Webhooks />} />
          <Route path="/orgs/:orgId/sso" element={<SingleSignOn />} />
          <Route path="/orgs/:orgId/usage" element={<Usage />} />
          <Route path="/orgs/:orgId/members" element={<Members />} />
          <Route path="/orgs/:orgId/crawl" element={<Crawl />} />
          <Route path="/orgs/:orgId/files" element={<Files />} />
          <Route path="/orgs/:orgId/search" element={<Search />} />
          <Route path="/orgs/:orgId/takes" element={<Takes />} />
          <Route path="/invite" element={<AcceptInvite />} />
          <Route path="/billing/success" element={<CheckoutReturn status="success" />} />
          <Route path="/billing/cancelled" element={<CheckoutReturn status="cancelled" />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </>
  );
}

export function App({ cfg, auth }: { cfg: AppConfig; auth: UserManager }) {
  // Before sign-in the browser's language is all we know; the session then uses the saved choice.
  return (
    <I18nProvider lang={pickLang(null)}>
      <BrowserRouter basename="/app">
        <Routes>
          <Route path="/callback" element={<Callback auth={auth} />} />
          <Route path="/company-sign-in" element={<CompanySignIn auth={auth} client={apiClient(() => undefined)} />} />
          <Route
            path="*"
            element={
              <SessionProvider cfg={cfg} auth={auth}>
                <Shell />
              </SessionProvider>
            }
          />
        </Routes>
      </BrowserRouter>
    </I18nProvider>
  );
}
