import { afterEach, describe, expect, it, vi } from "vitest";

import { fetchHealth } from "./client";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("fetchHealth", () => {
  it("retourne l'état de l'API", async () => {
    const health = { status: "ok", version: "0.1.0", environment: "development" };
    vi.stubGlobal("fetch", vi.fn(async () => Response.json(health)));

    await expect(fetchHealth()).resolves.toEqual(health);
  });

  it("retourne null si l'API est injoignable", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("fetch failed"))));

    await expect(fetchHealth()).resolves.toBeNull();
  });
});
