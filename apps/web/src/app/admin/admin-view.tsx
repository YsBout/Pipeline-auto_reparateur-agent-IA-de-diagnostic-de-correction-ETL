"use client";

import Link from "next/link";

import { useApp, useResource } from "@/components/app-context";
import { Card, ensureOk, useAction } from "@/components/forms";
import { ArrowRightIcon, DatabaseIcon, PauseIcon, SlidersIcon, UsersIcon, WrenchIcon } from "@/components/icons";
import { ActionError, AppShell, ErrorBox } from "@/components/shell";
import { PageHeader, type TabItem, Tabs } from "@/components/ui";
import { StateDot } from "@/components/wiring";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import { AgentProfiles } from "./agent-profiles";
import { Bench } from "./bench";
import { AuditLog, SensitiveActions } from "./data";
import { PolicyEditor } from "./policy";
import { Scim } from "./scim";
import { AccessMatrix, Members, ServiceAccounts } from "./team";

type Membership = Schemas["TenantMembership"];

export function AdminView() {
  return <AppShell>{() => <Admin />}</AppShell>;
}

function Admin() {
  const { t, membership } = useApp();
  if (!membership) return null;
  const can = (permission: string) => membership.permissions.includes(permission as never);
  const tenantId = membership.tenant.id;
  // Un onglet par domaine, selon les permissions de l'utilisateur.
  const tabs: TabItem[] = [];
  if (can("policies:manage")) {
    tabs.push(
      {
        id: "agent",
        label: t.tabAgent,
        icon: PauseIcon,
        content: (
          <>
            <AgentSwitch membership={membership} />
            <PolicyEditor tenantId={tenantId} scope="agent" />
            <AgentProfiles tenantId={tenantId} />
          </>
        ),
      },
      { id: "policy", label: t.tabPolicy, icon: SlidersIcon, content: <PolicyEditor tenantId={tenantId} scope="policy" /> },
    );
  }
  if (can("users:manage")) {
    tabs.push({
      id: "team",
      label: t.tabTeam,
      icon: UsersIcon,
      content: (
        <>
          <Members tenantId={tenantId} />
          <AccessMatrix membership={membership} />
          <ServiceAccounts membership={membership} />
          <Scim tenantId={tenantId} />
        </>
      ),
    });
  }
  if (can("diagnostics:run")) {
    tabs.push({ id: "bench", label: t.tabBench, icon: WrenchIcon, content: <Bench tenantId={tenantId} /> });
  }
  if (can("audit:read") || can("data:export") || can("tenant:delete")) {
    tabs.push({
      id: "data",
      label: t.tabData,
      icon: DatabaseIcon,
      content: (
        <>
          {can("audit:read") && <AuditLog membership={membership} canExport={can("audit:export")} />}
          {(can("data:export") || can("tenant:delete")) && (
            <SensitiveActions membership={membership} canExport={can("data:export")} canDelete={can("tenant:delete")} />
          )}
        </>
      ),
    });
  }
  return (
    <div className="space-y-6">
      <PageHeader title={t.administration} description={t.administrationIntro} />
      <Tabs items={tabs} label={t.administration} />
    </div>
  );
}

// Arrêt d'urgence (F-27) : un interrupteur qui dit l'état, puis les pipelines et leur
// niveau d'autonomie (F-26), réglé sur la fiche de chaque pipeline.
function AgentSwitch({ membership }: { membership: Membership }) {
  const { t, reloadMe } = useApp();
  const tenantId = membership.tenant.id;
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useResource(
    () => api.GET("/v1/tenants/{tenant_id}/pipelines", { params: { path } }).then(unwrap),
    [tenantId],
  );
  const action = useAction();
  const paused = membership.tenant.agent_paused;
  const toggle = () =>
    action.run(async () => {
      ensureOk(await api.PUT("/v1/tenants/{tenant_id}/agent", { params: { path }, body: { paused: !paused } }));
      reloadMe();
    });

  return (
    <Card title={t.agentSwitchTitle}>
      <div
        className={`flex items-center gap-4 rounded-lg border p-4 ${
          paused ? "border-amber-500/40 bg-amber-500/5" : "bg-surface-muted/40"
        }`}
      >
        <StateDot state={paused ? "paused" : "ok"} />
        <span className="min-w-0 flex-1">
          <span className="block text-sm font-medium first-letter:uppercase">{paused ? t.paused : t.active}</span>
          <span className="block text-xs text-muted">{paused ? t.agentStopped : t.agentRunning}</span>
        </span>
        <button
          type="button"
          role="switch"
          aria-checked={!paused}
          aria-label={paused ? t.resumeAgent : t.pauseAgent}
          title={paused ? t.resumeAgent : t.pauseAgent}
          disabled={action.busy}
          onClick={toggle}
          className={`relative h-6 w-11 shrink-0 rounded-full transition-colors disabled:opacity-50 ${
            paused ? "bg-[var(--neutral-1)]" : "bg-emerald-600"
          }`}
        >
          <span
            className={`absolute top-0.5 size-5 rounded-full bg-white shadow-sm transition-[left] ${paused ? "left-0.5" : "left-[22px]"}`}
          />
        </button>
      </div>
      {error && <ErrorBox message={error} onRetry={reload} />}
      {data && data.length === 0 && <p className="text-sm text-muted">{t.noPipelines}</p>}
      {data && data.length > 0 && (
        <ul className="divide-y rounded-lg border text-sm">
          {data.map((pipeline) => (
            <li key={pipeline.id}>
              <Link
                href={`/pipelines/${pipeline.id}`}
                className="flex items-center gap-3 px-3 py-2.5 transition-colors hover:bg-surface-muted/60"
              >
                <StateDot state={paused || pipeline.agent_paused ? "paused" : "ok"} />
                <span className="min-w-0 flex-1 truncate font-medium">{pipeline.name}</span>
                <span className="text-muted">
                  {pipeline.agent_paused ? t.paused : pipeline.autonomy_level === 0 ? t.autonomy0 : t.autonomy1}
                </span>
                <ArrowRightIcon className="size-4 text-muted" />
              </Link>
            </li>
          ))}
        </ul>
      )}
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}
