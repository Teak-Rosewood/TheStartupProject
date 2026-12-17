import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { unwrap, type ApiClient } from "@tsp/api-client";

export interface Step {
  id: "team" | "story" | "plan" | "key" | "webhook";
  label: string;
  to: string;
  done: boolean;
}

/** Who sees the checklist: the people who set an organization up. */
export const canSeeOnboarding = (role: string) => role === "owner" || role === "admin";

export const hiddenKey = (orgId: string) => `tsp:onboarding-hidden:${orgId}`;

/**
 * Reads what the organization already has through calls the app already makes. A check that fails
 * (a role without access, a module turned off) leaves its step out rather than showing it undone.
 */
/** An organization with no subscription reports the plan "free", which does not count as choosing one. */
export const isPaid = (plan: string | null | undefined) => !!plan && plan !== "free";

export async function loadSteps(client: ApiClient, orgId: string): Promise<Step[]> {
  const org = { params: { path: { org_id: orgId } } };
  const base = `/orgs/${orgId}`;
  const checks: [Step["id"], string, string, () => Promise<boolean>][] = [
    [
      "team",
      "Invite a teammate",
      `${base}/members`,
      async () => (await unwrap(client.GET("/api/orgs/{org_id}/members", org))).length > 1,
    ],
    [
      "story",
      "Write your first story",
      `${base}/stories/new`,
      async () =>
        (
          await unwrap(
            client.GET("/api/cms/items", { params: { header: { "x-org-id": orgId }, query: { limit: 1 } } }),
          )
        ).total > 0,
    ],
    ["plan", "Choose a plan", `${base}/billing`, async () => isPaid((await unwrap(client.GET("/api/orgs/{org_id}/billing", org))).plan)],
    ["key", "Create an API key", `${base}/keys`, async () => (await unwrap(client.GET("/api/orgs/{org_id}/api-keys", org))).length > 0],
    [
      "webhook",
      "Add a webhook",
      `${base}/webhooks`,
      async () => (await unwrap(client.GET("/api/orgs/{org_id}/webhooks", org))).length > 0,
    ],
  ];
  const results = await Promise.allSettled(checks.map(([, , , check]) => check()));
  return checks.flatMap(([id, label, to], i) => {
    const r = results[i];
    return r.status === "fulfilled" ? [{ id, label, to, done: r.value }] : [];
  });
}

function isHidden(orgId: string): boolean {
  try {
    return localStorage.getItem(hiddenKey(orgId)) === "1";
  } catch {
    return false;
  }
}

/** A "Get started" list at the top of an organization's page; gone once every step is done or it is hidden. */
export function Onboarding({ client, orgId }: { client: ApiClient; orgId: string }) {
  const [steps, setSteps] = useState<Step[] | null>(null);
  const [hidden, setHidden] = useState(() => isHidden(orgId));

  useEffect(() => {
    if (hidden) return;
    let live = true;
    loadSteps(client, orgId).then((s) => live && setSteps(s));
    return () => {
      live = false;
    };
  }, [client, orgId, hidden]);

  if (hidden || !steps || steps.length === 0 || steps.every((s) => s.done)) return null;
  const done = steps.filter((s) => s.done).length;

  const hide = () => {
    try {
      localStorage.setItem(hiddenKey(orgId), "1");
    } catch {
      // private mode: it shows again next visit
    }
    setHidden(true);
  };

  return (
    <section aria-label="Get started">
      <h2>Get started</h2>
      <p>
        {done} of {steps.length} done
      </p>
      <ul>
        {steps.map((s) => (
          <li key={s.id}>
            {s.done ? (
              <s>{s.label}</s>
            ) : (
              <Link to={s.to}>{s.label}</Link>
            )}
            {s.done && <span aria-label="done"> ✓</span>}
          </li>
        ))}
      </ul>
      <button onClick={hide}>Hide this</button>
    </section>
  );
}
