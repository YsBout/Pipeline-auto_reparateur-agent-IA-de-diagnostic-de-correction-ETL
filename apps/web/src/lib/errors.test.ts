import { describe, expect, it } from "vitest";

import { buildEnvelope, mask, parseDsn, parseStack } from "./errors";

describe("erreurs vers Sentry", () => {
  it("lit le DSN et refuse ce qui n'en est pas un", () => {
    expect(parseDsn("https://abc123@o42.ingest.de.sentry.io/77")).toEqual({
      endpoint: "https://o42.ingest.de.sentry.io/api/77/envelope/",
      publicKey: "abc123",
    });
    expect(parseDsn("")).toBeNull();
    expect(parseDsn("pas un dsn")).toBeNull();
    expect(parseDsn("http://abc@sentry.local/1")).toBeNull();
  });

  it("masque les données sensibles", () => {
    const text = mask("échec pour jean.dupont@exemple.fr avec Bearer eyJhbGciOiJIUzI1NiJ9.x, commande 12345678");
    expect(text).not.toContain("jean.dupont");
    expect(text).not.toContain("eyJhbGci");
    expect(text).not.toContain("12345678");
    expect(text).toContain("<EMAIL>");
  });

  it("lit les piles V8 et Firefox, sans requête ni fragment", () => {
    const v8 = "Error: x\n    at load (http://localhost:3000/_next/app.js?v=1:10:5)\n    at http://localhost:3000/main.js:2:1";
    expect(parseStack(v8)).toEqual([
      { function: "?", filename: "http://localhost:3000/main.js", lineno: 2, colno: 1 },
      { function: "load", filename: "http://localhost:3000/_next/app.js", lineno: 10, colno: 5 },
    ]);
    expect(parseStack("load@http://localhost:3000/app.js#t:3:4")[0]).toMatchObject({
      function: "load",
      filename: "http://localhost:3000/app.js",
    });
  });

  it("construit une enveloppe étiquetée par tenant, sans jeton dans l'adresse", () => {
    const envelope = buildEnvelope(
      new TypeError("échec pour ada@exemple.fr"),
      { release: "abc", environment: "staging", tenantId: "t1", url: "http://localhost:3000/invitations/accept#token=secret" },
      "e1",
      new Date("2026-10-25T10:00:00Z"),
    );
    const [header, item, event] = envelope.split("\n").map((line) => JSON.parse(line));
    expect(header.event_id).toBe("e1");
    expect(item.type).toBe("event");
    expect(event.tags).toEqual({ service: "web", tenant_id: "t1" });
    expect(event.release).toBe("abc");
    expect(event.request.url).toBe("http://localhost:3000/invitations/accept");
    expect(event.exception.values[0]).toMatchObject({ type: "TypeError", value: "échec pour <EMAIL>" });
    expect(envelope).not.toContain("secret");
  });
});
