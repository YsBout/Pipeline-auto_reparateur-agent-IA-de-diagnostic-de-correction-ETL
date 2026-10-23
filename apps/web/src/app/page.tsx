import { Suspense } from "react";
import { connection } from "next/server";

import { API_URL, fetchHealth } from "@/lib/api/client";

async function ApiStatus() {
  await connection();
  const health = await fetchHealth();

  return health
    ? `En ligne · version ${health.version} · ${health.environment}`
    : "Injoignable : lancez `make dev-api`.";
}

export default function Home() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-1 flex-col gap-6 px-6 py-24">
      <h1 className="text-3xl font-semibold tracking-tight">Pipeline auto-réparateur</h1>
      <p className="text-zinc-600 dark:text-zinc-400">
        Environnement de développement. L&apos;interface viendra s&apos;ajouter ici.
      </p>
      <section className="rounded-lg border border-zinc-200 p-4 dark:border-zinc-800">
        <h2 className="font-medium">API</h2>
        <p className="mt-1 font-mono text-sm">{API_URL}</p>
        <p className="mt-2 text-sm">
          <Suspense fallback="Vérification…">
            <ApiStatus />
          </Suspense>
        </p>
      </section>
    </main>
  );
}
