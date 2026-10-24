import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, errorMessage, fetchHealth, unwrap } from "./client";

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

describe("unwrap", () => {
  it("renvoie les données d'une réponse réussie", () => {
    expect(unwrap({ data: { ok: true }, response: new Response(null, { status: 200 }) })).toEqual({ ok: true });
  });

  it("lève une ApiError avec le message de FastAPI", () => {
    const call = () =>
      unwrap({ error: { detail: "permission requise : fixes:approve" }, response: new Response(null, { status: 403 }) });
    expect(call).toThrow(ApiError);
    expect(call).toThrow("permission requise : fixes:approve");
  });

  it("résume les erreurs de validation", () => {
    expect(errorMessage({ detail: [{ msg: "champ requis" }, { msg: "trop long" }] }, 422)).toBe(
      "champ requis ; trop long",
    );
    expect(errorMessage(undefined, 500)).toBe("HTTP 500");
  });
});
