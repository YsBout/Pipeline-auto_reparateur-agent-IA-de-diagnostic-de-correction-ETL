"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { api, unwrap } from "@/lib/api/client";

import { useApp, useResource } from "./app-context";
import { button, primary, useAction } from "./forms";
import { DatabaseIcon, SparkIcon } from "./icons";
import { ActionError } from "./shell";

// La démonstration n'existe qu'en développement, pour qui gère les connecteurs.
export function useDemoAvailable(): boolean {
  const { membership } = useApp();
  const { data } = useResource(() => api.GET("/health").then(unwrap), []);
  return (
    data?.environment === "development" &&
    (membership?.permissions.includes("connectors:manage") ?? false)
  );
}

// Lance la démonstration : base « client » locale reliée au tenant, pipeline dbt en panne,
// échec signalé ; puis ouvre l'incident pour suivre la réparation en direct.
export function DemoPanel({ tenantId, onClose }: { tenantId: string; onClose?: () => void }) {
  const { t } = useApp();
  const router = useRouter();
  const action = useAction();

  const [cleaned, setCleaned] = useState<string | null>(null);
  const clean = () => {
    if (!window.confirm(t.demoCleanConfirm)) return;
    action.run(async () => {
      const result = unwrap(
        await api.DELETE("/v1/tenants/{tenant_id}/demo", { params: { path: { tenant_id: tenantId } } }),
      );
      setCleaned(
        t.demoCleaned
          .replace("{incidents}", String(result.incidents))
          .replace("{pipelines}", String(result.pipelines)),
      );
    });
  };

  const launch = () =>
    action.run(async () => {
      const result = unwrap(
        await api.POST("/v1/tenants/{tenant_id}/demo", { params: { path: { tenant_id: tenantId } } }),
      );
      if (result.incident_id) router.push(`/incidents/${result.incident_id}?demo=1`);
    });

  return (
    <section className="w-full rounded-xl border border-indigo-200 bg-brand-soft/60 p-5 shadow-sm dark:border-indigo-900">
      <div className="flex items-start gap-3">
        <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-brand text-white dark:text-zinc-950">
          <DatabaseIcon className="size-5" />
        </span>
        <div className="min-w-0 flex-1 space-y-2">
          <h2 className="text-base font-semibold">{t.demoTitle}</h2>
          <p className="text-sm text-muted">{t.demoIntro}</p>
          <ol className="list-decimal space-y-1 pl-5 text-sm">
            <li>{t.demoStepDatabase}</li>
            <li>{t.demoStepPipeline}</li>
            <li>{t.demoStepFailure}</li>
            <li>{t.demoStepWatch}</li>
          </ol>
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <button type="button" className={primary} disabled={action.busy} onClick={launch}>
              <SparkIcon className="size-4" />
              {action.busy ? t.demoRunning : t.demoLaunch}
            </button>
            <button type="button" className={button} disabled={action.busy} onClick={clean}>
              {t.demoClean}
            </button>
            {onClose && (
              <button type="button" className={button} onClick={onClose}>
                {t.cancel}
              </button>
            )}
          </div>
          {cleaned && <p className="text-sm text-emerald-700 dark:text-emerald-300">{cleaned}</p>}
          {action.error !== null && <ActionError error={action.error} />}
        </div>
      </div>
    </section>
  );
}

export function DemoButton({ onClick }: { onClick: () => void }) {
  const { t } = useApp();
  return (
    <button type="button" className={button} onClick={onClick}>
      <SparkIcon className="size-4 text-brand" />
      {t.demoLaunch}
    </button>
  );
}
