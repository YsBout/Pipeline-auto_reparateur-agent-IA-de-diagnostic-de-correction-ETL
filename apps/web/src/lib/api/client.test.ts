import { describe, expect, it } from "vitest";

import { ApiError, errorMessage, unwrap } from "./client";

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
