import { afterEach, describe, expect, it, vi } from "vitest";

import { AuthError, needsRefresh, qrCodeSource, sessionFromHash, sessionFromTokens, signInWithPassword } from "./auth";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("session", () => {
  it("calcule l'expiration depuis la durée de vie du jeton", () => {
    const session = sessionFromTokens(
      { access_token: "a", refresh_token: "r", expires_in: 3600, user: { email: "ada@exemple.fr" } },
      1_000,
    );
    expect(session).toEqual({ accessToken: "a", refreshToken: "r", expiresAt: 4_600, email: "ada@exemple.fr" });
  });

  it("renouvelle une minute avant l'expiration", () => {
    const session = { accessToken: "a", refreshToken: "r", expiresAt: 1_000, email: null };
    expect(needsRefresh(session, 900)).toBe(false);
    expect(needsRefresh(session, 950)).toBe(true);
  });

  it("lit la session du lien magique dans le fragment", () => {
    const session = sessionFromHash("#access_token=a&refresh_token=r&expires_in=60&expires_at=2000");
    expect(session).toMatchObject({ accessToken: "a", refreshToken: "r", expiresAt: 2_000 });
    expect(sessionFromHash("#error=access_denied")).toBeNull();
  });
});

describe("signInWithPassword", () => {
  it("appelle Supabase Auth et renvoie la session", async () => {
    const fetch = vi.fn(async () =>
      Response.json({ access_token: "a", refresh_token: "r", expires_in: 60, user: { email: "ada@exemple.fr" } }),
    );
    vi.stubGlobal("fetch", fetch);

    const session = await signInWithPassword("ada@exemple.fr", "secret");

    expect(session.accessToken).toBe("a");
    const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toMatch(/\/auth\/v1\/token\?grant_type=password$/);
    expect(JSON.parse(String(init.body))).toEqual({ email: "ada@exemple.fr", password: "secret" });
  });

  it("remonte le message de refus", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json({ error_description: "Invalid login credentials" }, { status: 400 })),
    );
    await expect(signInWithPassword("ada@exemple.fr", "faux")).rejects.toThrow(AuthError);
  });
});

describe("double authentification", () => {
  const token = (claims: object) =>
    `x.${btoa(JSON.stringify(claims)).replace(/=+$/, "").replace(/\+/g, "-").replace(/\//g, "_")}.y`;

  it("lit le niveau d'assurance du jeton", async () => {
    const { sessionAal } = await import("./auth");
    const session = (claims: object) => ({ accessToken: token(claims), refreshToken: "r", expiresAt: 0, email: null });
    expect(sessionAal(session({ aal: "aal2", sub: "é" }))).toBe("aal2");
    expect(sessionAal(session({ sub: "u" }))).toBe("aal1");
    expect(sessionAal({ accessToken: "illisible", refreshToken: "r", expiresAt: 0, email: null })).toBe("aal1");
    expect(sessionAal(null)).toBe("aal1");
  });
});

describe("QR code de la double authentification", () => {
  it("transforme le SVG brut de l'API en image affichable", () => {
    const source = qrCodeSource('<svg xmlns="http://www.w3.org/2000/svg"><path fill="#000"/></svg>');
    expect(source.startsWith("data:image/svg+xml;charset=utf-8,")).toBe(true);
    expect(source).toContain("%23000");
  });

  it("garde une adresse data: déjà prête", () => {
    expect(qrCodeSource("data:image/png;base64,AAA")).toBe("data:image/png;base64,AAA");
  });
});
