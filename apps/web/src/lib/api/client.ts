import createClient, { type Middleware } from "openapi-fetch";

import { accessToken } from "../auth";
import type { components, paths } from "./schema";

export type Health = components["schemas"]["Health"];
export type Schemas = components["schemas"];

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

// Client typé généré depuis l'OpenAPI de FastAPI (`pnpm gen:api`).
export const api = createClient<paths>({
  baseUrl: API_URL,
  // Résolu à chaque appel, pour suivre un `fetch` remplacé (tests, instrumentation).
  fetch: (request) => globalThis.fetch(request),
});

// Jeton Supabase de l'utilisateur sur chaque appel ; l'API applique les permissions.
const withToken: Middleware = {
  async onRequest({ request }) {
    const token = await accessToken();
    if (token) request.headers.set("Authorization", `Bearer ${token}`);
    return request;
  },
};
api.use(withToken);

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

// Message lisible d'une réponse en erreur de FastAPI (`detail` texte ou liste de validation).
export function errorMessage(error: unknown, status: number): string {
  const detail = (error as { detail?: unknown } | undefined)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail.map((d) => (d as { msg?: string }).msg ?? String(d)).join(" ; ");
  }
  return `HTTP ${status}`;
}

// Données d'une réponse réussie, ou ApiError avec le message de l'API.
export function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.error !== undefined || !result.response.ok) {
    throw new ApiError(result.response.status, errorMessage(result.error, result.response.status));
  }
  return result.data as T;
}

export async function fetchHealth(): Promise<Health | null> {
  try {
    const { data } = await api.GET("/health", { cache: "no-store" });
    return data ?? null;
  } catch {
    return null;
  }
}
