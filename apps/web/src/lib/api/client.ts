import createClient from "openapi-fetch";

import type { components, paths } from "./schema";

export type Health = components["schemas"]["Health"];

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

// Client typé généré depuis l'OpenAPI de FastAPI (`pnpm gen:api`).
export const api = createClient<paths>({
  baseUrl: API_URL,
  // Résolu à chaque appel, pour suivre un `fetch` remplacé (tests, instrumentation).
  fetch: (request) => globalThis.fetch(request),
});

export async function fetchHealth(): Promise<Health | null> {
  try {
    const { data } = await api.GET("/health", { cache: "no-store" });
    return data ?? null;
  } catch {
    return null;
  }
}
