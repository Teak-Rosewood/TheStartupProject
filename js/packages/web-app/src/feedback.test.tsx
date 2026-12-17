import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import { Feedback } from "./feedback";
import * as session from "./session";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

function withSession(handler: (req: Request) => Response | Promise<Response>) {
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
    handler(input instanceof Request ? input : new Request(input, init)),
  );
  vi.spyOn(session, "useSession").mockReturnValue({
    cfg: {} as never, api: {} as never, client: apiClient(() => "tok", fetcher as typeof fetch),
    reload: async () => {}, signOut: async () => {},
    me: { sub: "s", email: "a@b.c", name: null, organizations: [] },
  });
  return fetcher;
}

const show = (path = "/orgs/o1/usage") =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <Feedback />
    </MemoryRouter>,
  );

afterEach(() => vi.restoreAllMocks());

describe("feedback", () => {
  it("sends the kind, the message and the page it came from", async () => {
    const sent: unknown[] = [];
    withSession(async (req) => {
      sent.push({ url: new URL(req.url).pathname, method: req.method, body: await req.json() });
      return json({ id: 1, status: "received" }, 201);
    });
    show();
    fireEvent.click(screen.getByText("Feedback"));
    const send = screen.getByText("Send") as HTMLButtonElement;
    expect(send.disabled).toBe(true); // nothing to send yet
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "bug" } });
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Export does nothing" } });
    fireEvent.click(screen.getByText("Send"));
    await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/we read every message/));
    expect(sent).toEqual([
      { url: "/api/feedback", method: "POST", body: { kind: "bug", message: "Export does nothing", path: "/orgs/o1/usage" } },
    ]);
  });

  it("shows the server's reason and keeps the message when sending fails", async () => {
    withSession(() => json({ error: { type: "rate_limited", message: "too many requests, try again later" } }, 429));
    show("/");
    fireEvent.click(screen.getByText("Feedback"));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Hello" } });
    fireEvent.click(screen.getByText("Send"));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("too many requests, try again later"));
    expect((screen.getByRole("textbox") as HTMLTextAreaElement).value).toBe("Hello");
  });

  it("can be closed without sending", () => {
    const fetcher = withSession(() => json({}));
    show();
    fireEvent.click(screen.getByText("Feedback"));
    fireEvent.click(screen.getByText("Cancel"));
    expect(screen.getByText("Feedback")).toBeTruthy();
    expect(fetcher).not.toHaveBeenCalled();
  });
});
