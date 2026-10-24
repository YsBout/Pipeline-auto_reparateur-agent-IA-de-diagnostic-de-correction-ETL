"use client";

import { useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { button, Card, ensureOk, Field, input, primary, useAction } from "@/components/forms";
import { ActionError, ErrorBox } from "@/components/shell";
import { API_URL, api, type Schemas, unwrap } from "@/lib/api/client";
import { formatDate } from "@/lib/i18n";

// Connexion Git (F-06) : l'App GitHub s'installe chez GitHub, qui renvoie vers /git/github/callback.
export function GitHub({ tenantId }: { tenantId: string }) {
  const { t } = useApp();
  const action = useAction();
  return (
    <Card title="GitHub">
      <p className="text-sm text-zinc-600 dark:text-zinc-400">{t.githubHelp}</p>
      <button
        type="button"
        className={primary}
        disabled={action.busy}
        onClick={() =>
          action.run(async () => {
            const { url } = unwrap(
              await api.GET("/v1/tenants/{tenant_id}/git/github/install-url", {
                params: { path: { tenant_id: tenantId } },
              }),
            );
            window.location.assign(url);
          })
        }
      >
        {t.connectGithub}
      </button>
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

// Connexion GitLab (F-06) : jeton d'accès de projet ou de groupe (compte robot aux droits limités).
export function GitLab({ tenantId }: { tenantId: string }) {
  const { t, locale } = useApp();
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useResource(
    () => api.GET("/v1/tenants/{tenant_id}/git/connections", { params: { path } }).then(unwrap),
    [tenantId],
  );
  const [baseUrl, setBaseUrl] = useState("https://gitlab.com");
  const [token, setToken] = useState("");
  const [webhookToken, setWebhookToken] = useState<string | null>(null);
  const action = useAction();
  const connection = data?.find((c) => c.provider === "gitlab");
  return (
    <Card title="GitLab">
      <p className="text-sm text-zinc-600 dark:text-zinc-400">{t.gitlabHelp}</p>
      {error && <ErrorBox message={error} onRetry={reload} />}
      {connection && (
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <span>
            {t.gitlabConnected} <strong>{connection.account_login}</strong> · {connection.base_url} ·{" "}
            {formatDate(locale, connection.created_at)}
          </span>
          <button
            type="button"
            className={button}
            disabled={action.busy}
            onClick={() =>
              action.run(async () => {
                ensureOk(await api.DELETE("/v1/tenants/{tenant_id}/git/gitlab", { params: { path } }));
                setWebhookToken(null);
                reload();
              })
            }
          >
            {t.remove}
          </button>
        </div>
      )}
      {webhookToken && (
        <div role="status" className="space-y-1 rounded bg-amber-50 p-3 text-sm text-amber-950">
          <p>{t.gitlabWebhookOnce}</p>
          <p>
            {t.gitlabWebhookUrl} : <code>{`${API_URL}/v1/webhooks/gitlab`}</code>
          </p>
          <p>
            {t.gitlabWebhookSecret} : <code>{webhookToken}</code>
          </p>
        </div>
      )}
      <form
        className="grid gap-3 md:grid-cols-3"
        onSubmit={(event) => {
          event.preventDefault();
          action.run(async () => {
            const connected = unwrap(
              await api.PUT("/v1/tenants/{tenant_id}/git/gitlab", {
                params: { path },
                body: { base_url: baseUrl, token },
              }),
            );
            setToken("");
            setWebhookToken(connected.webhook_token);
            reload();
          });
        }}
      >
        <Field label={t.gitlabUrl}>
          <input className={`${input} w-full`} required value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} />
        </Field>
        <Field label={t.gitlabToken}>
          <input
            className={`${input} w-full`}
            type="password"
            autoComplete="off"
            required
            value={token}
            onChange={(e) => setToken(e.target.value)}
          />
        </Field>
        <div className="flex items-end">
          <button type="submit" className={primary} disabled={action.busy}>
            {connection ? t.gitlabReplace : t.gitlabConnect}
          </button>
        </div>
      </form>
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

const HEALTH_STYLE: Record<string, string> = {
  ok: "bg-emerald-100 text-emerald-900",
  error: "bg-red-100 text-red-900",
  unknown: "bg-zinc-100 text-zinc-700",
};

// Connecteurs d'orchestrateur (F-03) et sources en lecture seule (F-07), puis leur affectation.
export function Connectors({ tenantId }: { tenantId: string }) {
  const { t, locale } = useApp();
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useResource(
    () =>
      Promise.all([
        api.GET("/v1/tenants/{tenant_id}/connectors", { params: { path } }).then(unwrap),
        api.GET("/v1/tenants/{tenant_id}/pipelines", { params: { path } }).then(unwrap),
      ]),
    [tenantId],
  );
  const action = useAction();
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <p className="text-zinc-500">{t.loading}</p>;
  const [connectors, pipelines] = data;
  const airflow = connectors.filter((c) => c.kind === "airflow");
  const sources = connectors.filter((c) => c.kind === "postgres" || c.kind === "s3");

  const updateRepository = (pipelineId: string, body: Schemas["PipelineUpdate"]) =>
    action.run(async () => {
      unwrap(
        await api.PATCH("/v1/tenants/{tenant_id}/pipelines/{pipeline_id}", {
          params: { path: { tenant_id: tenantId, pipeline_id: pipelineId } },
          body,
        }),
      );
    });

  const assign = (pipelineId: string, slot: "connector" | "source", connectorId: string) =>
    action.run(async () => {
      const options = {
        params: { path: { tenant_id: tenantId, pipeline_id: pipelineId } },
        body: { connector_id: connectorId || null },
      };
      ensureOk(
        slot === "connector"
          ? await api.PUT("/v1/tenants/{tenant_id}/pipelines/{pipeline_id}/connector", options)
          : await api.PUT("/v1/tenants/{tenant_id}/pipelines/{pipeline_id}/source", options),
      );
    });

  return (
    <Card title={t.connectors}>
      {connectors.length > 0 && (
        <table className="w-full text-left text-sm">
          <tbody>
            {connectors.map((connector) => (
              <tr key={connector.id} className="border-t border-zinc-100 dark:border-zinc-800">
                <td className="py-2 pr-3">
                  {connector.name}{" "}
                  <span className="ml-2 text-xs text-zinc-500">{connector.kind}</span>
                </td>
                <td className="py-2 pr-3">
                  <span className={`rounded px-2 py-0.5 text-xs ${HEALTH_STYLE[connector.health]}`}>
                    {{ ok: t.healthOk, error: t.healthError, unknown: t.healthUnknown }[connector.health]}
                  </span>
                  {connector.last_error && (
                    <span className="ml-2 text-xs text-red-800">{connector.last_error}</span>
                  )}
                </td>
                <td className="py-2 pr-3 text-xs text-zinc-500">
                  {connector.last_checked_at ? formatDate(locale, connector.last_checked_at) : ""}
                </td>
                <td className="space-x-2 py-2 text-right whitespace-nowrap">
                  <button
                    type="button"
                    className={button}
                    disabled={action.busy}
                    onClick={() =>
                      action.run(async () => {
                        unwrap(
                          await api.POST("/v1/tenants/{tenant_id}/connectors/{connector_id}/check", {
                            params: { path: { tenant_id: tenantId, connector_id: connector.id } },
                          }),
                        );
                        reload();
                      })
                    }
                  >
                    {t.check}
                  </button>
                  <button
                    type="button"
                    className={button}
                    disabled={action.busy}
                    onClick={() =>
                      action.run(async () => {
                        ensureOk(
                          await api.DELETE("/v1/tenants/{tenant_id}/connectors/{connector_id}", {
                            params: { path: { tenant_id: tenantId, connector_id: connector.id } },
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
        </table>
      )}
      <NewConnector tenantId={tenantId} onCreated={reload} />
      {pipelines.length > 0 && (
        <div className="space-y-2">
          <h3 className="text-sm font-semibold">{t.assignment}</h3>
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-zinc-500">
              <tr>
                <th className="py-1 pr-3">{t.pipeline}</th>
                <th className="py-1 pr-3">{t.repository}</th>
                <th className="py-1 pr-3">{t.orchestratorConnector}</th>
                <th className="py-1">{t.dataSource}</th>
              </tr>
            </thead>
            <tbody>
              {pipelines.map((pipeline) => (
                <tr key={pipeline.id} className="border-t border-zinc-100 dark:border-zinc-800">
                  <td className="py-2 pr-3">{pipeline.name}</td>
                  <td className="py-2 pr-3">
                    <div className="flex gap-1">
                      <select
                        className={input}
                        aria-label={t.gitProvider}
                        defaultValue={pipeline.git_provider}
                        disabled={action.busy}
                        onChange={(e) =>
                          updateRepository(pipeline.id, {
                            git_provider: e.target.value as Schemas["PipelineUpdate"]["git_provider"],
                          })
                        }
                      >
                        <option value="github">{"GitHub"}</option>
                        <option value="gitlab">{"GitLab"}</option>
                      </select>
                      <input
                        className={input}
                        aria-label={t.repository}
                        placeholder="groupe/projet"
                        defaultValue={pipeline.repository ?? ""}
                        disabled={action.busy}
                        onBlur={(e) => {
                          const value = e.target.value.trim();
                          if (value && value !== pipeline.repository) {
                            updateRepository(pipeline.id, { repository: value });
                          }
                        }}
                      />
                    </div>
                  </td>
                  {(
                    [
                      ["connector", airflow, pipeline.connector_id],
                      ["source", sources, pipeline.source_connector_id],
                    ] as const
                  ).map(([slot, choices, current]) => (
                    <td key={slot} className="py-2 pr-3">
                      <select
                        className={input}
                        defaultValue={current ?? ""}
                        disabled={action.busy || choices.length === 0}
                        onChange={(e) => assign(pipeline.id, slot, e.target.value)}
                      >
                        <option value="">{t.none}</option>
                        {choices.map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.name}
                          </option>
                        ))}
                      </select>
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

function NewConnector({ tenantId, onCreated }: { tenantId: string; onCreated: () => void }) {
  const { t } = useApp();
  const [kind, setKind] = useState<Schemas["ConnectorCreate"]["kind"]>("airflow");
  const [name, setName] = useState("");
  const [config, setConfig] = useState<Record<string, string>>({});
  const [secret, setSecret] = useState("");
  const action = useAction();
  const fields =
    kind === "airflow"
      ? [
          ["base_url", t.baseUrl, "https://airflow.exemple.fr"],
          ["api_version", t.apiVersion, "v1"],
          ["auth", t.authMode, "basic"],
          ["username", t.username, ""],
        ]
      : kind === "s3"
        ? [
            ["endpoint", t.s3Endpoint, "https://s3.fr-par.scw.cloud"],
            ["bucket", t.s3Bucket, ""],
            ["region", t.s3Region, "fr-par"],
            ["prefix", t.s3Prefix, "exports/"],
            ["access_key_id", t.s3AccessKey, ""],
          ]
        : [
            ["host", t.host, "db.exemple.fr"],
            ["port", t.port, "5432"],
            ["database", t.database, ""],
            ["user", t.username, ""],
            ["sslmode", "SSL", "require"],
            ["default_schema", t.defaultSchema, "public"],
          ];
  return (
    <form
      className="space-y-3 border-t border-zinc-100 pt-4 dark:border-zinc-800"
      onSubmit={(event) => {
        event.preventDefault();
        action.run(async () => {
          const cleaned = Object.fromEntries(
            Object.entries(config)
              .filter(([, v]) => v.trim() !== "")
              .map(([k, v]) => [k, k === "port" ? Number(v) : v]),
          );
          unwrap(
            await api.POST("/v1/tenants/{tenant_id}/connectors", {
              params: { path: { tenant_id: tenantId } },
              body: { kind, name, config: cleaned, secret: secret || null },
            }),
          );
          setName("");
          setConfig({});
          setSecret("");
          onCreated();
        });
      }}
    >
      <h3 className="text-sm font-semibold">{t.newConnector}</h3>
      <div className="grid gap-3 md:grid-cols-3">
        <Field label={t.kind}>
          <select
            className={`${input} w-full`}
            value={kind}
            onChange={(e) => {
              setKind(e.target.value as typeof kind);
              setConfig({});
            }}
          >
            <option value="airflow">{"Airflow"}</option>
            <option value="postgres">{`PostgreSQL (${t.readOnlySource})`}</option>
            <option value="s3">{`${t.s3Files} (${t.readOnlySource})`}</option>
          </select>
        </Field>
        <Field label={t.tenantName}>
          <input className={`${input} w-full`} required value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        {fields.map(([key, label, placeholder]) => (
          <Field key={key} label={label}>
            <input
              className={`${input} w-full`}
              placeholder={placeholder}
              value={config[key] ?? ""}
              onChange={(e) => setConfig({ ...config, [key]: e.target.value })}
            />
          </Field>
        ))}
        <Field
          label={kind === "airflow" ? t.secretAirflow : kind === "s3" ? t.s3SecretKey : t.password}
        >
          <input
            className={`${input} w-full`}
            type="password"
            autoComplete="off"
            value={secret}
            onChange={(e) => setSecret(e.target.value)}
          />
        </Field>
      </div>
      <p className="text-xs text-zinc-500">{t.secretHelp}</p>
      {kind === "s3" && <p className="text-xs text-zinc-500">{t.s3Help}</p>}
      <button type="submit" className={primary} disabled={action.busy}>
        {t.create}
      </button>
      {action.error !== null && <ActionError error={action.error} />}
    </form>
  );
}

