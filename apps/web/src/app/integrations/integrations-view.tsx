"use client";

import { useApp } from "@/components/app-context";
import { AppShell } from "@/components/shell";

import { Connectors, GitHub, GitLab } from "./connectors";
import { LlmProfiles } from "./llm";
import { NotificationChannels, Webhooks } from "./outbound";

export function IntegrationsView() {
  return <AppShell>{(tenantId) => <Integrations tenantId={tenantId} />}</AppShell>;
}

function Integrations({ tenantId }: { tenantId: string }) {
  const { t, membership } = useApp();
  const can = (permission: string) =>
    membership?.permissions.includes(permission as never) ?? false;
  return (
    <div className="space-y-8">
      <h1 className="text-2xl font-semibold">{t.integrations}</h1>
      {can("connectors:manage") && <GitHub tenantId={tenantId} />}
      {can("connectors:manage") && <GitLab tenantId={tenantId} />}
      {can("connectors:manage") && <Connectors tenantId={tenantId} />}
      {can("llm:manage") && <LlmProfiles tenantId={tenantId} />}
      {can("policies:manage") && <NotificationChannels tenantId={tenantId} />}
      {can("connectors:manage") && <Webhooks tenantId={tenantId} />}
    </div>
  );
}
