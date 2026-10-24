"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { useApp } from "@/components/app-context";
import { api, unwrap } from "@/lib/api/client";

export function GitHubCallback() {
  const { t, session, setTenantId } = useApp();
  const params = useSearchParams();
  const [state, setState] = useState<"pending" | "done" | "failed">("pending");
  const started = useRef(false);

  useEffect(() => {
    if (!session || started.current) return;
    started.current = true;
    const installation = Number(params.get("installation_id"));
    const code = params.get("code");
    const signed = params.get("state");
    if (!installation || !code || !signed) {
      void Promise.resolve().then(() => setState("failed"));
      return;
    }
    // L'API vérifie le `state` signé et, par OAuth, que l'utilisateur a accès à l'installation.
    api
      .POST("/v1/git/github/callback", { body: { installation_id: installation, code, state: signed } })
      .then(unwrap)
      .then((connected) => {
        setTenantId(connected.tenant_id);
        setState("done");
      })
      .catch(() => setState("failed"));
  }, [session, params, setTenantId]);

  return (
    <main className="mx-auto max-w-md space-y-3 px-6 py-16 text-sm">
      <p>
        {state === "pending" ? t.githubConnecting : state === "done" ? t.githubConnected : t.githubFailed}
      </p>
      {state !== "pending" && (
        <Link className="underline" href="/integrations">
          {t.integrations}
        </Link>
      )}
    </main>
  );
}
