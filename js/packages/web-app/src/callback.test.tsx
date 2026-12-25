import { render, screen } from "@testing-library/react";
import type { UserManager } from "oidc-client-ts";
import { StrictMode } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { Callback } from "./App";

describe("sign-in callback", () => {
  it("uses the sign-in state once, also when effects run twice", async () => {
    const done = vi.fn(async () => ({ state: "/back" }));
    const auth = { signinRedirectCallback: done } as unknown as UserManager;
    render(
      <StrictMode>
        <MemoryRouter initialEntries={["/callback"]}>
          <Routes>
            <Route path="/callback" element={<Callback auth={auth} />} />
            <Route path="/back" element={<p>arrived</p>} />
          </Routes>
        </MemoryRouter>
      </StrictMode>,
    );
    expect(await screen.findByText("arrived")).toBeTruthy();
    expect(done).toHaveBeenCalledTimes(1);
  });
});
