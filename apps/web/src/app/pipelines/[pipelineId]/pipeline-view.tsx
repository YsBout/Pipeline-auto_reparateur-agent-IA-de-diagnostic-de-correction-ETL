"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { use } from "react";

import { useApp, useResource } from "@/components/app-context";
import { button, Card, ensureOk, Field, input, quietDanger, useAction } from "@/components/forms";
import { ArrowLeftIcon, CheckIcon } from "@/components/icons";
import { RepairRail } from "@/components/rail";
import { ActionError, AppShell, ErrorBox } from "@/components/shell";
import { Badge, CardSkeleton, EmptyState, StatusBadge } from "@/components/ui";
import { WiringDiagram } from "@/components/wiring";
import { Contracts } from "@/app/integrations/contracts";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import { timeAgo } from "@/lib/charts";

import { usePipelines } from "../data";

const ORCHESTRATOR_KINDS = new Set<string>(["airflow", "prefect", "dagster", "dbt_cloud"]);
const SOURCE_KINDS = new Set<string>(["postgres", "s3"]);

export function PipelineView({ params }: { params: Promise<{ pipelineId: string }> }) {
  const { pipelineId } = use(params);
  return <AppShell>{(tenantId) => <Pipeline tenantId={tenantId} pipelineId={pipelineId} />}</AppShell>;
}

function Pipeline({ tenantId, pipelineId }: { tenantId: string; pipelineId: string }) {
  const { t, membership } = useApp();
  const { data, error, reload, canConnect } = usePipelines(tenantId);
  const canPolicy = membership?.permissions.includes("policies:manage") ?? false;
  const back = (
    <Link href="/pipelines" className="inline-flex items-center gap-1.5 text-sm text-muted hover:text-foreground">
      <ArrowLeftIcon className="size-4" />
      {t.backToPipelines}
    </Link>
  );
  if (error && !data) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  const row = data.rows.find((r) => r.pipeline.id === pipelineId);
  if (!row)
    return (
      <div className="space-y-6">
        {back}
        <EmptyState icon={CheckIcon} title={t.pipelineNotFound}>
          {t.pipelinesIntro}
        </EmptyState>
      </div>
    );
  const { pipeline, nodes, incidents } = row;
  return (
    <div className="space-y-6">
      {back}
      <header className="space-y-1">
        <h1 className="text-2xl font-semibold tracking-tight">{pipeline.name}</h1>
        <p className="font-mono text-xs text-muted">
          {pipeline.orchestrator} · {pipeline.external_id}
        </p>
      </header>
      <Card title={t.wiringTitle} description={t.wiringHelp}>
        <WiringDiagram nodes={nodes} />
      </Card>
      <div className="grid items-start gap-6 xl:grid-cols-[1fr_24rem]">
        <div className="min-w-0 space-y-6">
          <PipelineIncidents incidents={incidents} />
          {canConnect && <Contracts tenantId={tenantId} pipelineId={pipeline.id} />}
        </div>
        {(canConnect || canPolicy) && (
          <Settings
            tenantId={tenantId}
            pipeline={pipeline}
            connectors={data.connectors}
            canConnect={canConnect}
            canPolicy={canPolicy}
            onSaved={reload}
          />
        )}
      </div>
    </div>
  );
}

function PipelineIncidents({ incidents }: { incidents: Schemas["Incident"][] }) {
  const { t, locale } = useApp();
  const intl = locale === "fr" ? "fr-FR" : "en-GB";
  return (
    <Card title={t.pipelineIncidents}>
      {incidents.length === 0 ? (
        <p className="text-sm text-muted">{t.noIncidentForPipeline}</p>
      ) : (
        <ul className="-mx-2 divide-y">
          {incidents.slice(0, 10).map((incident) => (
            <li key={incident.id}>
              <Link
                href={`/incidents/${incident.id}`}
                className="flex items-center gap-4 rounded-lg px-2 py-3 transition-colors hover:bg-surface-muted"
              >
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge status={incident.status} />
                    <RepairRail incident={incident} />
                    {incident.category && <span className="font-mono text-xs text-muted">{incident.category}</span>}
                  </div>
                  <p className="truncate font-mono text-xs text-muted">{incident.error_message}</p>
                </div>
                <span className="shrink-0 text-xs text-muted">{timeAgo(incident.created_at, intl)}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

// Réglages du pipeline, regroupés : raccordement (gestion des intégrations), autonomie et
// pause de l'agent (politique). Chaque partie n'apparaît qu'avec la permission qui la modifie.
function Settings({
  tenantId,
  pipeline,
  connectors,
  canConnect,
  canPolicy,
  onSaved,
}: {
  tenantId: string;
  pipeline: Schemas["Pipeline"];
  connectors: Schemas["Connector"][] | null;
  canConnect: boolean;
  canPolicy: boolean;
  onSaved: () => void;
}) {
  const { t } = useApp();
  const router = useRouter();
  const action = useAction();
  const path = { tenant_id: tenantId, pipeline_id: pipeline.id };
  const orchestrators = (connectors ?? []).filter((c) => ORCHESTRATOR_KINDS.has(c.kind));
  const sources = (connectors ?? []).filter((c) => SOURCE_KINDS.has(c.kind));

  const update = (body: Schemas["PipelineUpdate"]) =>
    action.run(async () => {
      unwrap(await api.PATCH("/v1/tenants/{tenant_id}/pipelines/{pipeline_id}", { params: { path }, body }));
      onSaved();
    });
  const assign = (slot: "connector" | "source", connectorId: string) =>
    action.run(async () => {
      const options = { params: { path }, body: { connector_id: connectorId || null } };
      ensureOk(
        slot === "connector"
          ? await api.PUT("/v1/tenants/{tenant_id}/pipelines/{pipeline_id}/connector", options)
          : await api.PUT("/v1/tenants/{tenant_id}/pipelines/{pipeline_id}/source", options),
      );
      onSaved();
    });

  return (
    <Card title={t.pipelineSettings}>
      {canConnect && (
        <div className="space-y-3">
          {pipeline.orchestrator !== "webhook" && (
            <Field label={t.orchestratorConnector}>
              <select
                className={`${input} w-full`}
                defaultValue={pipeline.connector_id ?? ""}
                disabled={action.busy}
                onChange={(e) => assign("connector", e.target.value)}
              >
                <option value="">{t.none}</option>
                {orchestrators.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            </Field>
          )}
          <Field label={t.dataSource}>
            <select
              className={`${input} w-full`}
              defaultValue={pipeline.source_connector_id ?? ""}
              disabled={action.busy}
              onChange={(e) => assign("source", e.target.value)}
            >
              <option value="">{t.none}</option>
              {sources.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </Field>
          {canPolicy && (
            <Field label={t.repository}>
              <input
                className={`${input} w-full`}
                placeholder="organisation/depot"
                defaultValue={pipeline.repository ?? ""}
                disabled={action.busy}
                onBlur={(e) => {
                  const value = e.target.value.trim();
                  if (value && value !== pipeline.repository) update({ repository: value });
                }}
              />
            </Field>
          )}
        </div>
      )}
      {canPolicy && (
        <div className={`space-y-3 ${canConnect ? "border-t pt-4" : ""}`}>
          <Field label={t.autonomy}>
            <select
              className={`${input} w-full`}
              value={pipeline.autonomy_level}
              disabled={action.busy}
              onChange={(e) => update({ autonomy_level: Number(e.target.value) as 0 | 1 })}
            >
              <option value={0}>{t.autonomy0}</option>
              <option value={1}>{t.autonomy1}</option>
            </select>
          </Field>
          <AgentProfileField tenantId={tenantId} pipeline={pipeline} onSaved={onSaved} />
          <div className="flex items-center justify-between gap-3 text-sm">
            <Badge tone={pipeline.agent_paused ? "warning" : "good"} dot>
              {pipeline.agent_paused ? t.paused : t.active}
            </Badge>
            <button
              type="button"
              className={button}
              disabled={action.busy}
              onClick={() => update({ agent_paused: !pipeline.agent_paused })}
            >
              {pipeline.agent_paused ? t.resumePipeline : t.pausePipeline}
            </button>
          </div>
        </div>
      )}
      {canConnect && (
        <div className="flex flex-wrap items-center justify-between gap-3 border-t pt-4">
          <span className="text-xs text-muted">{t.deletePipelineHelp}</span>
          <button
            type="button"
            className={quietDanger}
            disabled={action.busy}
            onClick={() => {
              if (!window.confirm(t.deletePipelineConfirm.replace("{name}", pipeline.name))) return;
              action.run(async () => {
                unwrap(await api.DELETE("/v1/tenants/{tenant_id}/pipelines/{pipeline_id}", { params: { path } }));
                router.push("/pipelines");
              });
            }}
          >
            {t.deletePipeline}
          </button>
        </div>
      )}
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

// Profil d'agent du pipeline (docs/SYSTEME_MULTI_AGENT.md) : moteur et agents spécialisés propres
// à ce pipeline ; sans profil, les réglages du tenant s'appliquent.
function AgentProfileField({
  tenantId,
  pipeline,
  onSaved,
}: {
  tenantId: string;
  pipeline: Schemas["Pipeline"];
  onSaved: () => void;
}) {
  const { t } = useApp();
  const action = useAction();
  const { data } = useResource(
    () => api.GET("/v1/tenants/{tenant_id}/agent-profiles", { params: { path: { tenant_id: tenantId } } }).then(unwrap),
    [tenantId],
  );
  return (
    <Field label={t.agentProfile}>
      <select
        className={`${input} w-full`}
        value={pipeline.agent_profile_id ?? ""}
        disabled={action.busy || !data}
        onChange={(e) =>
          action.run(async () => {
            ensureOk(
              await api.PUT("/v1/tenants/{tenant_id}/pipelines/{pipeline_id}/agent-profile", {
                params: { path: { tenant_id: tenantId, pipeline_id: pipeline.id } },
                body: { agent_profile_id: e.target.value || null },
              }),
            );
            onSaved();
          })
        }
      >
        <option value="">{t.agentProfileTenant}</option>
        {(data ?? []).map((profile) => (
          <option key={profile.id} value={profile.id}>
            {profile.name}
          </option>
        ))}
      </select>
      {action.error !== null && <ActionError error={action.error} />}
    </Field>
  );
}
