import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import { canSeeOnboarding, hiddenKey, isPaid, loadSteps, Onboarding } from "./onboarding";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

interface State {
  members?: number;
  stories: number;
  plan: string | null;
  keys: number;
  webhooks: number | "forbidden";
}

function clientFor(state: State) {
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const path = new URL(req.url).pathname;
    if (path === "/api/cms/items") {
      expect(req.headers.get("x-org-id")).toBe("o1");
      return json({ items: [], total: state.stories });
    }
    if (path.endsWith("/members"))
      return state.members === undefined ? json({}, 404) : json(Array.from({ length: state.members }, (_, i) => ({ sub: `u${i}` })));
    if (path.endsWith("/billing")) return json({ plan: state.plan, credits: 0 });
    if (path.endsWith("/api-keys")) return json(Array.from({ length: state.keys }, (_, i) => ({ id: `k${i}` })));
    if (path.endsWith("/webhooks"))
      return state.webhooks === "forbidden"
        ? json({ type: "forbidden", message: "no" }, 403)
        : json(Array.from({ length: state.webhooks }, (_, i) => ({ id: `w${i}` })));
    return json({}, 404);
  });
  return Object.assign(apiClient(() => "tok", fetcher as typeof fetch), { fetcher });
}

beforeEach(() => localStorage.clear());

describe("get started checklist", () => {
  it("ticks steps from what the organization has and leaves out checks it cannot read", async () => {
    const steps = await loadSteps(clientFor({ members: 1, stories: 2, plan: null, keys: 1, webhooks: "forbidden" }), "o1");
    expect(steps.map((s) => [s.id, s.done])).toEqual([
      ["team", false],
      ["story", true],
      ["plan", false],
      ["key", true],
    ]);
    expect(steps.find((s) => s.id === "plan")?.to).toBe("/orgs/o1/billing");
    expect(canSeeOnboarding("admin")).toBe(true);
    expect(canSeeOnboarding("member")).toBe(false);
  });

  it("does not count the free plan as choosing one", async () => {
    const steps = await loadSteps(clientFor({ members: 2, stories: 1, plan: "free", keys: 1, webhooks: 1 }), "o1");
    expect(steps.find((s) => s.id === "plan")?.done).toBe(false);
    expect(isPaid("free")).toBe(false);
    expect(isPaid(null)).toBe(false);
    expect(isPaid("pro_monthly")).toBe(true);
  });

  it("links the open steps and can be hidden for this organization", async () => {
    render(
      <MemoryRouter>
        <Onboarding client={clientFor({ stories: 0, plan: "pro", keys: 0, webhooks: 0 })} orgId="o1" />
      </MemoryRouter>,
    );
    expect(await screen.findByText("1 of 4 done")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Write your first story" }).getAttribute("href")).toBe("/orgs/o1/stories/new");
    expect(screen.queryByRole("link", { name: "Choose a plan" })).toBeNull();
    fireEvent.click(screen.getByText("Hide this"));
    expect(screen.queryByText("Get started")).toBeNull();
    expect(localStorage.getItem(hiddenKey("o1"))).toBe("1");
  });

  it("shows nothing once every step is done", async () => {
    const client = clientFor({ members: 2, stories: 1, plan: "pro", keys: 1, webhooks: 1 });
    const { container } = render(
      <MemoryRouter>
        <Onboarding client={client} orgId="o1" />
      </MemoryRouter>,
    );
    await waitFor(() => expect(client.fetcher).toHaveBeenCalledTimes(5));
    await new Promise((r) => setTimeout(r, 20));
    expect(container.textContent).toBe("");
  });
});
