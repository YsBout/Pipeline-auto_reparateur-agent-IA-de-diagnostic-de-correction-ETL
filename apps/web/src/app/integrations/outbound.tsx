"use client";

import { useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { button, Card, DataTable, ensureOk, Field, input, primary, quietDanger, td, tr, useAction } from "@/components/forms";
import { ActionError, ErrorBox } from "@/components/shell";
import { CardSkeleton } from "@/components/ui";
import { StateDot } from "@/components/wiring";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import { formatDate, type Messages } from "@/lib/i18n";

type Severity = Schemas["ChannelCreate"]["min_severity"];

// Canaux de notification (F-32) : e-mail ou Slack, par gravité et par pipeline.
export function NotificationChannels({ tenantId }: { tenantId: string }) {
  const { t } = useApp();
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useResource(
    () =>
      Promise.all([
        api.GET("/v1/tenants/{tenant_id}/notification-channels", { params: { path } }).then(unwrap),
        api.GET("/v1/tenants/{tenant_id}/pipelines", { params: { path } }).then(unwrap),
      ]),
    [tenantId],
  );
  const [kind, setKind] = useState<"email" | "slack">("email");
  const [name, setName] = useState("");
  const [target, setTarget] = useState("");
  const [severity, setSeverity] = useState<Severity>("warning");
  const [pipelineIds, setPipelineIds] = useState<string[]>([]);
  const [enabled, setEnabled] = useState(true);
  // Canal en cours de modification : le formulaire ci-dessous le reprend.
  const [editing, setEditing] = useState<Schemas["Channel"] | null>(null);
  const [adding, setAdding] = useState(false);
  const action = useAction();
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  const [channels, pipelines] = data;
  const reset = () => {
    setEditing(null);
    setAdding(false);
    setName("");
    setTarget("");
    setSeverity("warning");
    setPipelineIds([]);
    setEnabled(true);
  };
  const edit = (channel: Schemas["Channel"]) => {
    setEditing(channel);
    setKind(channel.kind);
    setName(channel.name);
    // L'URL Slack n'est jamais réaffichée : laissée vide, elle est gardée.
    setTarget(channel.kind === "email" ? channel.recipients.join(", ") : "");
    setSeverity(channel.min_severity);
    setPipelineIds(channel.pipeline_ids);
    setEnabled(channel.enabled);
  };
  const names = new Map(pipelines.map((p) => [p.id, p.name]));
  const severityLabel = { info: t.severityInfo, warning: t.severityWarning, critical: t.severityCritical };

  return (
    <Card
      title={t.alertsTitle}
      description={t.alertsHelp}
      actions={
        !adding && !editing && channels.length > 0 ? (
          <button type="button" className={button} onClick={() => setAdding(true)}>
            {t.addChannel}
          </button>
        ) : undefined
      }
    >
      {channels.length > 0 && (
        <ul className="divide-y rounded-lg border">
          {channels.map((channel) => (
            <li key={channel.id} className="flex flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
              <div className="min-w-48 flex-1 space-y-1">
                <p className="flex items-center gap-2">
                  <StateDot state={channel.enabled ? "ok" : "paused"} />
                  <span className="font-medium">{channel.name}</span>
                  <span className="text-xs text-muted">{channel.kind === "email" ? t.email : "Slack"}</span>
                  {!channel.enabled && <span className="text-xs text-muted">{t.paused}</span>}
                </p>
                {channel.recipients.length > 0 && (
                  <p className="truncate pl-4 font-mono text-xs text-muted">{channel.recipients.join(", ")}</p>
                )}
              </div>
              <p className="w-72 text-xs text-muted">
                {t.severityRule.replace("{severity}", severityLabel[channel.min_severity])} ·{" "}
                {channel.pipeline_ids.length === 0
                  ? t.allPipelines
                  : channel.pipeline_ids.map((id) => names.get(id) ?? id).join(", ")}
              </p>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  className={button}
                  disabled={action.busy}
                  aria-pressed={editing?.id === channel.id}
                  onClick={() => (editing?.id === channel.id ? reset() : edit(channel))}
                >
                  {t.edit}
                </button>
                <button
                  type="button"
                  className={quietDanger}
                  disabled={action.busy}
                  onClick={() =>
                    action.run(async () => {
                      ensureOk(
                        await api.DELETE("/v1/tenants/{tenant_id}/notification-channels/{channel_id}", {
                          params: { path: { tenant_id: tenantId, channel_id: channel.id } },
                        }),
                      );
                      reload();
                    })
                  }
                >
                  {t.remove}
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {(adding || editing || channels.length === 0) && (
      <form
        className="space-y-3 rounded-lg border border-dashed bg-surface-muted/30 p-4"
        onSubmit={(event) => {
          event.preventDefault();
          action.run(async () => {
            const settings = {
              name,
              min_severity: severity,
              pipeline_ids: pipelineIds,
              ...(kind === "email"
                ? { recipients: target.split(/[\s,;]+/).filter(Boolean) }
                : { slack_webhook_url: target || null }),
            };
            if (editing) {
              unwrap(
                await api.PATCH("/v1/tenants/{tenant_id}/notification-channels/{channel_id}", {
                  params: { path: { tenant_id: tenantId, channel_id: editing.id } },
                  body: { ...settings, enabled },
                }),
              );
            } else {
              unwrap(
                await api.POST("/v1/tenants/{tenant_id}/notification-channels", {
                  params: { path },
                  body: { kind, ...settings },
                }),
              );
            }
            reset();
            reload();
          });
        }}
      >
        <h3 className="text-sm font-medium">
          {editing ? t.editChannel.replace("{name}", editing.name) : t.newChannel}
        </h3>
        <div className="grid gap-3 md:grid-cols-4">
          <Field label={t.kind}>
            <select
              className={`${input} w-full`}
              value={kind}
              disabled={editing !== null}
              onChange={(e) => setKind(e.target.value as "email" | "slack")}
            >
              <option value="email">{t.email}</option>
              <option value="slack">{"Slack"}</option>
            </select>
          </Field>
          <Field label={t.tenantName}>
            <input className={`${input} w-full`} required value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label={kind === "email" ? t.recipients : t.slackWebhook}>
            <input
              className={`${input} w-full`}
              required={!(editing && kind === "slack")}
              type={kind === "slack" ? "password" : "text"}
              placeholder={
                kind === "email" ? "astreinte@exemple.fr" : editing ? t.keepSecret : "https://hooks.slack.com/…"
              }
              value={target}
              onChange={(e) => setTarget(e.target.value)}
            />
          </Field>
          <Field label={t.minSeverity}>
            <select className={`${input} w-full`} value={severity} onChange={(e) => setSeverity(e.target.value as Severity)}>
              {(["info", "warning", "critical"] as const).map((s) => (
                <option key={s} value={s}>
                  {severityLabel[s]}
                </option>
              ))}
            </select>
          </Field>
        </div>
        {pipelines.length > 0 && (
          <fieldset className="flex flex-wrap gap-3 text-sm">
            <legend className="mb-1 text-muted">{t.followedPipelines}</legend>
            {pipelines.map((p) => (
              <label key={p.id} className="flex items-center gap-1">
                <input
                  type="checkbox"
                  checked={pipelineIds.includes(p.id)}
                  onChange={(e) =>
                    setPipelineIds(
                      e.target.checked ? [...pipelineIds, p.id] : pipelineIds.filter((id) => id !== p.id),
                    )
                  }
                />
                {p.name}
              </label>
            ))}
          </fieldset>
        )}
        {editing && (
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
            {t.channelEnabled}
          </label>
        )}
        <div className="flex gap-2">
          <button type="submit" className={primary} disabled={action.busy}>
            {editing ? t.save : t.create}
          </button>
          {(editing || channels.length > 0) && (
            <button type="button" className={button} onClick={reset}>
              {t.cancel}
            </button>
          )}
        </div>
      </form>
      )}
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

// Webhooks sortants (F-35) : événements signés vers les systèmes du client.
export function Webhooks({ tenantId }: { tenantId: string }) {
  const { t } = useApp();
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useResource(
    () =>
      Promise.all([
        api.GET("/v1/tenants/{tenant_id}/webhooks", { params: { path } }).then(unwrap),
        api.GET("/v1/tenants/{tenant_id}/webhooks/events", { params: { path } }).then(unwrap),
      ]),
    [tenantId],
  );
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [events, setEvents] = useState<string[]>([]);
  const [secret, setSecret] = useState<string | null>(null);
  const [opened, setOpened] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const action = useAction();
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  const [endpoints, available] = data;

  return (
    <Card
      title={t.systemsTitle}
      description={t.webhooksHelp}
      actions={
        !adding && endpoints.length > 0 ? (
          <button type="button" className={button} onClick={() => setAdding(true)}>
            {t.addWebhook}
          </button>
        ) : undefined
      }
    >
      {endpoints.length > 0 && (
      <ul className="divide-y rounded-lg border">
      {endpoints.map((endpoint) => {
        const endpointPath = { tenant_id: tenantId, endpoint_id: endpoint.id };
        return (
          <li key={endpoint.id} className="space-y-2 px-4 py-3 text-sm">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <p className="flex min-w-48 flex-1 items-center gap-2">
                <StateDot state={endpoint.enabled ? "ok" : "error"} />
                <span className="font-medium">{endpoint.name}</span>
                <span className="truncate font-mono text-xs text-muted">{endpoint.url}</span>
              </p>
              <DeliveryStrip tenantId={tenantId} endpointId={endpoint.id} />
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  className={button}
                  aria-pressed={opened === endpoint.id}
                  onClick={() => setOpened(opened === endpoint.id ? null : endpoint.id)}
                >
                  {t.details}
                </button>
                <button
                  type="button"
                  className={button}
                  disabled={action.busy}
                  onClick={() =>
                    action.run(async () => {
                      unwrap(
                        await api.PATCH("/v1/tenants/{tenant_id}/webhooks/{endpoint_id}", {
                          params: { path: endpointPath },
                          body: { enabled: !endpoint.enabled },
                        }),
                      );
                      reload();
                    })
                  }
                >
                  {endpoint.enabled ? t.pausePipeline : t.resumePipeline}
                </button>
                <button
                  type="button"
                  className={quietDanger}
                  disabled={action.busy}
                  onClick={() =>
                    action.run(async () => {
                      ensureOk(
                        await api.DELETE("/v1/tenants/{tenant_id}/webhooks/{endpoint_id}", {
                          params: { path: endpointPath },
                        }),
                      );
                      reload();
                    })
                  }
                >
                  {t.remove}
                </button>
              </div>
            </div>
            {endpoint.disabled_reason && (
              <p className="pl-4 text-xs text-red-700 dark:text-red-400">{endpoint.disabled_reason}</p>
            )}
            <p className="pl-4 text-xs text-muted">
              {endpoint.events.length === 0 ? t.allEvents : endpoint.events.map((e) => eventLabel(t, e)).join(" · ")}
            </p>
            {opened === endpoint.id && <Deliveries tenantId={tenantId} endpointId={endpoint.id} />}
          </li>
        );
      })}
      </ul>
      )}
      {(adding || endpoints.length === 0) && (
      <form
        className="space-y-3 rounded-lg border border-dashed bg-surface-muted/30 p-4"
        onSubmit={(event) => {
          event.preventDefault();
          action.run(async () => {
            const created = unwrap(
              await api.POST("/v1/tenants/{tenant_id}/webhooks", {
                params: { path },
                body: { name, url, events },
              }),
            );
            setSecret(created.signing_secret);
            setAdding(false);
            setName("");
            setUrl("");
            setEvents([]);
            reload();
          });
        }}
      >
        <h3 className="text-sm font-medium">{t.newWebhook}</h3>
        <div className="grid gap-3 md:grid-cols-2">
          <Field label={t.tenantName}>
            <input className={`${input} w-full`} required value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label="URL (HTTPS)">
            <input
              className={`${input} w-full`}
              required
              type="url"
              pattern="https://.*"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
            />
          </Field>
        </div>
        <fieldset className="space-y-3 text-sm">
          <legend className="mb-1 text-muted">{t.followedEvents}</legend>
          {eventFamilies(available).map(([family, names]) => (
            <div key={family} className="space-y-1">
              <p className="text-xs font-medium">{t[family]}</p>
              <div className="grid gap-x-6 gap-y-1 sm:grid-cols-2 xl:grid-cols-3">
                {names.map((name) => (
                  <label key={name} className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={events.includes(name)}
                      onChange={(e) =>
                        setEvents(e.target.checked ? [...events, name] : events.filter((v) => v !== name))
                      }
                    />
                    <span>{eventLabel(t, name)}</span>
                    <span className="font-mono text-xs text-muted">{name}</span>
                  </label>
                ))}
              </div>
            </div>
          ))}
        </fieldset>
        <div className="flex gap-2">
          <button type="submit" className={primary} disabled={action.busy}>
            {t.create}
          </button>
          {endpoints.length > 0 && (
            <button type="button" className={button} onClick={() => setAdding(false)}>
              {t.cancel}
            </button>
          )}
        </div>
      </form>
      )}
      {secret && (
        <div className="space-y-1 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-100">
          <p>{t.signingSecretOnce}</p>
          <input readOnly className={`${input} w-full font-mono text-xs`} value={secret} onFocus={(e) => e.target.select()} />
        </div>
      )}
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

function Deliveries({ tenantId, endpointId }: { tenantId: string; endpointId: string }) {
  const { t, locale } = useApp();
  const { data, error } = useResource(
    () =>
      api
        .GET("/v1/tenants/{tenant_id}/webhooks/{endpoint_id}/deliveries", {
          params: { path: { tenant_id: tenantId, endpoint_id: endpointId } },
        })
        .then(unwrap),
    [tenantId, endpointId],
  );
  if (error) return <ErrorBox message={error} />;
  if (!data) return <CardSkeleton />;
  if (data.length === 0) return <p className="text-xs text-muted">{t.noDeliveries}</p>;
  return (
    <DataTable dense>
      <tbody>
        {data.map((d) => (
          <tr key={d.id} className={tr}>
            <td className={td}>{formatDate(locale, d.created_at)}</td>
            <td className={`${td} font-mono`}>{d.event}</td>
            <td className={`${td} ${d.status === "delivered" ? "text-emerald-700 dark:text-emerald-300" : "text-red-700 dark:text-red-300"}`}>
              {d.status} {d.response_status ?? ""}
            </td>
            <td className={td}>{d.error}</td>
          </tr>
        ))}
      </tbody>
    </DataTable>
  );
}

// Événements des webhooks en clair, rangés par famille ; le nom technique reste à côté.
const EVENT_LABELS: Record<string, keyof Messages> = {
  "incident.opened": "tlOpened",
  "incident.resolved": "tlResolved",
  "agent.escalated": "tlEscalated",
  "fix.submitted": "tlSubmitted",
  "fix.approved": "tlApproved",
  "fix.rejected": "tlRejected",
  "fix.verification_failed": "tlVerificationFailed",
  "fix.rollback_proposed": "tlRollbackProposed",
  "fix.held_by_policy": "tlHeld",
  "fix.approval_recorded": "tlApprovalRecorded",
  "fix.approval_policy_bypassed": "evPolicyBypassed",
  "connector.unhealthy": "evConnectorDown",
  "connector.recovered": "evConnectorUp",
};

function eventLabel(t: Messages, name: string): string {
  const key = EVENT_LABELS[name];
  return key ? t[key] : name;
}

function eventFamilies(names: string[]): [keyof Messages, string[]][] {
  const family = (name: string): keyof Messages =>
    name.startsWith("incident.") || name.startsWith("agent.")
      ? "evFamilyIncidents"
      : name.startsWith("fix.")
        ? "evFamilyFixes"
        : name.startsWith("connector.")
          ? "evFamilyConnectors"
          : "evFamilyOther";
  const order: (keyof Messages)[] = ["evFamilyIncidents", "evFamilyFixes", "evFamilyConnectors", "evFamilyOther"];
  return order
    .map((key): [keyof Messages, string[]] => [key, names.filter((n) => family(n) === key)])
    .filter(([, list]) => list.length > 0);
}

// Les dernières livraisons d'un webhook, un point chacune (la plus récente à droite).
function DeliveryStrip({ tenantId, endpointId }: { tenantId: string; endpointId: string }) {
  const { t, locale } = useApp();
  const { data } = useResource(
    () =>
      api
        .GET("/v1/tenants/{tenant_id}/webhooks/{endpoint_id}/deliveries", {
          params: { path: { tenant_id: tenantId, endpoint_id: endpointId } },
        })
        .then(unwrap),
    [tenantId, endpointId],
  );
  if (!data || data.length === 0) return <span className="text-xs text-muted">{t.noDeliveries}</span>;
  const recent = [...data].slice(0, 20).reverse();
  return (
    <span className="inline-flex items-center gap-1" role="img" aria-label={t.lastDeliveries}>
      {recent.map((d) => (
        <span
          key={d.id}
          title={`${formatDate(locale, d.created_at)} · ${eventLabel(t, d.event)} · ${d.status}`}
          className={`size-1.5 rounded-full ${d.status === "delivered" ? "bg-emerald-500" : "bg-red-500"}`}
        />
      ))}
    </span>
  );
}
