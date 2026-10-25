"use client";

import { useApp } from "@/components/app-context";
import { BellIcon, GitBranchIcon, PlugIcon, SparkIcon } from "@/components/icons";
import { AppShell } from "@/components/shell";
import { PageHeader, type TabItem, Tabs } from "@/components/ui";

import { Bitbucket, Connectors, GitHub, GitLab } from "./connectors";
import { Contracts } from "./contracts";
import { LlmProfiles } from "./llm";
import { NotificationChannels, Webhooks } from "./outbound";

export function IntegrationsView() {
  return <AppShell>{(tenantId) => <Integrations tenantId={tenantId} />}</AppShell>;
}

function Integrations({ tenantId }: { tenantId: string }) {
  const { t, membership } = useApp();
  const can = (permission: string) =>
    membership?.permissions.includes(permission as never) ?? false;
  // Un onglet par famille d'intégrations, selon les permissions de l'utilisateur.
  const tabs: TabItem[] = [];
  if (can("connectors:manage")) {
    tabs.push(
      {
        id: "git",
        label: t.tabGit,
        icon: GitBranchIcon,
        content: (
          <div className="grid gap-6 xl:grid-cols-2">
            <GitHub tenantId={tenantId} />
            <GitLab tenantId={tenantId} />
            <Bitbucket tenantId={tenantId} />
          </div>
        ),
      },
      {
        id: "connectors",
        label: t.tabConnectors,
        icon: PlugIcon,
        content: (
          <div className="space-y-6">
            <Connectors tenantId={tenantId} />
            <Contracts tenantId={tenantId} />
          </div>
        ),
      },
    );
  }
  if (can("llm:manage")) {
    tabs.push({ id: "llm", label: t.tabLlm, icon: SparkIcon, content: <LlmProfiles tenantId={tenantId} /> });
  }
  if (can("policies:manage") || can("connectors:manage")) {
    tabs.push({
      id: "notifications",
      label: t.tabNotifications,
      icon: BellIcon,
      content: (
        <>
          {can("policies:manage") && <NotificationChannels tenantId={tenantId} />}
          {can("connectors:manage") && <Webhooks tenantId={tenantId} />}
        </>
      ),
    });
  }
  return (
    <div className="space-y-6">
      <PageHeader title={t.integrations} description={t.integrationsIntro} />
      <Tabs items={tabs} label={t.integrations} />
    </div>
  );
}
