import { describe, expect, it } from "vitest";
import { bearerToken } from "./auth";

describe("bearerToken", () => {
  it("sends the ID token, which carries the verified email", () => {
    expect(bearerToken({ id_token: "id", access_token: "access" })).toBe("id");
  });

  it("falls back to the access token when there is no ID token", () => {
    expect(bearerToken({ id_token: undefined, access_token: "access" })).toBe("access");
    expect(bearerToken({ id_token: "", access_token: "access" })).toBe("access");
  });

  it("sends nothing when signed out", () => {
    expect(bearerToken(null)).toBeUndefined();
    expect(bearerToken(undefined)).toBeUndefined();
  });
});
