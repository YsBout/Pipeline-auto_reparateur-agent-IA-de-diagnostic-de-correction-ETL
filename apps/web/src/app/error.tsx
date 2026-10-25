"use client";

import { useEffect } from "react";

import { reportError } from "@/lib/errors";

// Erreur de rendu d'une page : signalée à Sentry, puis proposition de réessayer.
export default function PageError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  useEffect(() => {
    reportError(error);
  }, [error]);

  return (
    <main className="mx-auto max-w-md space-y-3 p-8 text-center">
      <h1 className="text-lg font-semibold">Une erreur est survenue · Something went wrong</h1>
      <p className="text-sm text-muted">L’incident a été signalé. · The error has been reported.</p>
      <button
        type="button"
        className="rounded-lg border border-line px-3 py-1.5 text-sm font-medium"
        onClick={reset}
      >
        Réessayer · Try again
      </button>
    </main>
  );
}
