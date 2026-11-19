"use client";

import { useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { button, Card, DataTable, ensureOk, Field, input, primary, td, tr, useAction } from "@/components/forms";
import { ActionError, ErrorBox } from "@/components/shell";
import { CardSkeleton } from "@/components/ui";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import { formatDate } from "@/lib/i18n";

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
  const action = useAction();
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  const [channels, pipelines] = data;
  const reset = () => {
    setEditing(null);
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
    <Card title={t.notifications}>
      {channels.length > 0 && (
        <DataTable>
          <tbody>
            {channels.map((channel) => (
              <tr key={channel.id} className={tr}>
                <td className={td}>
                  {channel.name}{" "}
                  <span className="ml-2 text-xs text-muted">{channel.kind}</span>
                  {!channel.enabled && <span className="ml-2 text-xs text-red-700 dark:text-red-300">{t.paused}</span>}
                </td>
                <td className={`${td} text-xs`}>{channel.recipients.join(", ")}</td>
                <td className={td}>
                  {t.minSeverity} : {severityLabel[channel.min_severity]}
                </td>
                <td className={`${td} text-xs text-muted`}>
                  {channel.pipeline_ids.length === 0
                    ? t.allPipelines
                    : channel.pipeline_ids.map((id) => names.get(id) ?? id).join(", ")}
                </td>
                <td className={`${td} space-x-2 whitespace-nowrap text-right`}>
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
                    className={button}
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
                </td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      )}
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
        <h3 className="text-sm font-semibold">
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
          {editing && (
            <button type="button" className={button} onClick={reset}>
              {t.cancel}
            </button>
          )}
        </div>
      </form>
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
  const action = useAction();
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  const [endpoints, available] = data;

  return (
    <Card title={t.webhooks}>
      <p className="text-sm text-muted">{t.webhooksHelp}</p>
      {endpoints.map((endpoint) => {
        const endpointPath = { tenant_id: tenantId, endpoint_id: endpoint.id };
        return (
          <div key={endpoint.id} className="space-y-2 border-t pt-3 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{endpoint.name}</span>
              <span className="font-mono text-xs text-muted">{endpoint.url}</span>
              <span className={endpoint.enabled ? "text-emerald-700 dark:text-emerald-300" : "text-red-700 dark:text-red-300"}>
                {endpoint.enabled ? t.active : t.paused}
              </span>
              {endpoint.disabled_reason && <span className="text-xs text-red-700 dark:text-red-300">{endpoint.disabled_reason}</span>}
              <div className="ml-auto space-x-2">
                <button type="button" className={button} onClick={() => setOpened(opened === endpoint.id ? null : endpoint.id)}>
                  {t.deliveries}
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
                  className={button}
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
            <div className="text-xs text-muted">
              {endpoint.events.length === 0 ? t.allEvents : endpoint.events.join(", ")}
            </div>
            {opened === endpoint.id && <Deliveries tenantId={tenantId} endpointId={endpoint.id} />}
          </div>
        );
      })}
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
            setName("");
            setUrl("");
            setEvents([]);
            reload();
          });
        }}
      >
        <h3 className="text-sm font-semibold">{t.newWebhook}</h3>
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
        <fieldset className="flex flex-wrap gap-3 text-sm">
          <legend className="mb-1 text-muted">{t.followedEvents}</legend>
          {available.map((name) => (
            <label key={name} className="flex items-center gap-1 font-mono text-xs">
              <input
                type="checkbox"
                checked={events.includes(name)}
                onChange={(e) =>
                  setEvents(e.target.checked ? [...events, name] : events.filter((v) => v !== name))
                }
              />
              {name}
            </label>
          ))}
        </fieldset>
        <button type="submit" className={primary} disabled={action.busy}>
          {t.create}
        </button>
      </form>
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
