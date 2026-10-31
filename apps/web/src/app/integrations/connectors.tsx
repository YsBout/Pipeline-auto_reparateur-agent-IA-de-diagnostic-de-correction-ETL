"use client";

import { useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { button, Card, DataTable, ensureOk, Field, input, primary, td, th, thead, tr, useAction } from "@/components/forms";
import { ActionError, ErrorBox } from "@/components/shell";
import { Badge, CardSkeleton, type Tone } from "@/components/ui";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import { formatDate } from "@/lib/i18n";

// Connexion Git (F-06) : l'App GitHub s'installe chez GitHub, qui renvoie vers /git/github/callback.
// Les dépôts ouverts à l'App s'affichent ; la connexion se détache du tenant.
export function GitHub({ tenantId }: { tenantId: string }) {
  const { t, locale } = useApp();
  const action = useAction();
  const { data, error, reload } = useResource(
    () =>
      api
        .GET("/v1/tenants/{tenant_id}/git/connections", { params: { path: { tenant_id: tenantId } } })
        .then(unwrap),
    [tenantId],
  );
  const connection = data?.find((c) => c.provider === "github");
  return (
    <Card title="GitHub">
      <p className="text-sm text-muted">{t.githubHelp}</p>
      {error && <ErrorBox message={error} onRetry={reload} />}
      {connection && (
        <div className="space-y-2 rounded-lg border p-3 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>
              {t.githubConnectedAs.replace("{account}", connection.account_login)}
              <span className="ml-2 text-xs text-muted">{formatDate(locale, connection.created_at)}</span>
            </span>
            <span className="space-x-2 whitespace-nowrap">
              <a
                className={button}
                href={`https://github.com/settings/installations/${connection.installation_id}`}
                target="_blank"
                rel="noreferrer"
              >
                {t.manageOnGithub}
              </a>
              <button
                type="button"
                className={button}
                disabled={action.busy}
                onClick={() => {
                  if (!window.confirm(t.githubDisconnectConfirm)) return;
                  action.run(async () => {
                    ensureOk(
                      await api.DELETE("/v1/tenants/{tenant_id}/git/connections/{provider}", {
                        params: { path: { tenant_id: tenantId, provider: "github" } },
                      }),
                    );
                    reload();
                  });
                }}
              >
                {t.disconnect}
              </button>
            </span>
          </div>
          <div>
            <span className="text-xs text-muted">{t.connectedRepositories}</span>
            {connection.repositories == null ? (
              <p className="text-xs text-muted">{t.repositoriesUnavailable}</p>
            ) : connection.repositories.length === 0 ? (
              <p className="text-xs text-muted">{t.noRepositories}</p>
            ) : (
              <ul className="mt-1 flex flex-wrap gap-2">
                {connection.repositories.map((name) => (
                  <li key={name}>
                    <a
                      className="rounded-md border px-2 py-0.5 font-mono text-xs hover:bg-surface-muted"
                      href={`https://github.com/${name}`}
                      target="_blank"
                      rel="noreferrer"
                    >
                      {name}
                    </a>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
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
        {connection ? t.changeGithubRepositories : t.connectGithub}
      </button>
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

// Connecteurs scrutés dont on lit les runs ; leurs pipelines y sont rattachés (F-03, F-04).
const ORCHESTRATOR_KINDS = new Set<string>(["airflow", "prefect", "dagster", "dbt_cloud"]);

const HEALTH_TONES: Record<string, Tone> = { ok: "good", error: "critical", unknown: "neutral" };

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
  const [editing, setEditing] = useState<string | null>(null);
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  const [connectors, pipelines] = data;
  const edited = connectors.find((c) => c.id === editing);
  const airflow = connectors.filter((c) => ORCHESTRATOR_KINDS.has(c.kind));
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
        <DataTable>
          <tbody>
            {connectors.map((connector) => (
              <tr key={connector.id} className={tr}>
                <td className={td}>
                  {connector.name}{" "}
                  <span className="ml-2 text-xs text-muted">{connector.kind}</span>
                </td>
                <td className={td}>
                  <Badge tone={HEALTH_TONES[connector.health] ?? "neutral"} dot>
                    {{ ok: t.healthOk, error: t.healthError, unknown: t.healthUnknown }[connector.health]}
                  </Badge>
                  {connector.last_error && (
                    <span className="ml-2 text-xs text-red-700 dark:text-red-300">{connector.last_error}</span>
                  )}
                </td>
                <td className={`${td} text-xs text-muted`}>
                  {connector.last_checked_at ? formatDate(locale, connector.last_checked_at) : ""}
                </td>
                <td className={`${td} space-x-2 whitespace-nowrap text-right`}>
                  <button
                    type="button"
                    className={button}
                    disabled={action.busy}
                    aria-pressed={editing === connector.id}
                    onClick={() => setEditing(editing === connector.id ? null : connector.id)}
                  >
                    {t.edit}
                  </button>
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
        </DataTable>
      )}
      {edited ? (
        <ConnectorForm
          key={edited.id}
          tenantId={tenantId}
          editing={edited}
          onDone={() => {
            setEditing(null);
            reload();
          }}
          onCancel={() => setEditing(null)}
        />
      ) : (
        <ConnectorForm tenantId={tenantId} onDone={reload} />
      )}
      <NewPipeline tenantId={tenantId} onCreated={reload} />
      {pipelines.length > 0 && (
        <div className="space-y-2">
          <h3 className="text-sm font-semibold">{t.assignment}</h3>
          <DataTable>
            <thead className={thead}>
              <tr>
                <th className={th}>{t.pipeline}</th>
                <th className={th}>{t.repository}</th>
                <th className={th}>{t.orchestratorConnector}</th>
                <th className={th}>{t.dataSource}</th>
              </tr>
            </thead>
            <tbody>
              {pipelines.map((pipeline) => (
                <tr key={pipeline.id} className={tr}>
                  <td className={td}>{pipeline.name}</td>
                  <td className={td}>
                    <div className="flex gap-1">
                      <input
                        className={input}
                        aria-label={t.repository}
                        placeholder="organisation/depot"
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
                    <td key={slot} className={td}>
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
          </DataTable>
        </div>
      )}
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

// Pipeline déclaré à la main : un connecteur d'orchestrateur ne scrute que les pipelines qui
// lui sont rattachés (le webhook, lui, crée le pipeline au premier échec reçu).
function NewPipeline({ tenantId, onCreated }: { tenantId: string; onCreated: () => void }) {
  const { t } = useApp();
  const empty = { name: "", orchestrator: "airflow" as Schemas["PipelineCreate"]["orchestrator"], external_id: "", repository: "" };
  const [form, setForm] = useState(empty);
  const action = useAction();
  return (
    <form
      className="space-y-3 rounded-lg border border-dashed bg-surface-muted/30 p-4"
      onSubmit={(event) => {
        event.preventDefault();
        action.run(async () => {
          unwrap(
            await api.POST("/v1/tenants/{tenant_id}/pipelines", {
              params: { path: { tenant_id: tenantId } },
              body: {
                name: form.name,
                orchestrator: form.orchestrator,
                external_id: form.external_id,
                repository: form.repository.trim() || null,
                autonomy_level: 1,
              },
            }),
          );
          setForm(empty);
          onCreated();
        });
      }}
    >
      <h3 className="text-sm font-semibold">{t.newPipeline}</h3>
      <div className="grid gap-3 md:grid-cols-4">
        <Field label={t.tenantName}>
          <input className={`${input} w-full`} required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        </Field>
        <Field label={t.orchestratorKind}>
          <select
            className={`${input} w-full`}
            value={form.orchestrator}
            onChange={(e) => setForm({ ...form, orchestrator: e.target.value as typeof form.orchestrator })}
          >
            <option value="airflow">{"Airflow"}</option>
            <option value="prefect">{"Prefect"}</option>
            <option value="dagster">{"Dagster"}</option>
            <option value="dbt">{"dbt Cloud"}</option>
            <option value="webhook">{"Webhook"}</option>
          </select>
        </Field>
        <Field label={t.pipelineExternalId}>
          <input
            className={`${input} w-full`}
            required
            placeholder="jaffle_shop_dbt"
            value={form.external_id}
            onChange={(e) => setForm({ ...form, external_id: e.target.value })}
          />
        </Field>
        <Field label={t.repository}>
          <input
            className={`${input} w-full`}
            placeholder="organisation/depot"
            value={form.repository}
            onChange={(e) => setForm({ ...form, repository: e.target.value })}
          />
        </Field>
      </div>
      <p className="text-xs text-muted">{t.newPipelineHelp}</p>
      <button type="submit" className={primary} disabled={action.busy}>
        {t.create}
      </button>
      {action.error !== null && <ActionError error={action.error} />}
    </form>
  );
}

// Création, ou modification d'un connecteur existant : son type est fixé, son secret n'est
// jamais réaffiché (laissé vide, il est gardé).
function ConnectorForm({
  tenantId,
  editing,
  onDone,
  onCancel,
}: {
  tenantId: string;
  editing?: Schemas["Connector"];
  onDone: () => void;
  onCancel?: () => void;
}) {
  const { t } = useApp();
  const [kind, setKind] = useState<Schemas["ConnectorCreate"]["kind"]>(editing?.kind ?? "airflow");
  const [name, setName] = useState(editing?.name ?? "");
  const [config, setConfig] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      Object.entries(editing?.config ?? {})
        .filter(([, v]) => v !== null && v !== undefined)
        .map(([k, v]) => [k, String(v)]),
    ),
  );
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
      : kind === "prefect"
        ? [["api_url", t.prefectApiUrl, "https://api.prefect.cloud/api/accounts/…/workspaces/…"]]
        : kind === "dagster"
          ? [
              ["graphql_url", t.dagsterGraphqlUrl, "https://acme.dagster.cloud/prod/graphql"],
              ["repository_location", t.dagsterLocation, ""],
              ["repository_name", t.dagsterRepository, "__repository__"],
            ]
          : kind === "dbt_cloud"
            ? [
                ["base_url", t.baseUrl, "https://cloud.getdbt.com"],
                ["account_id", t.dbtAccountId, "12345"],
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
      className="space-y-3 rounded-lg border border-dashed bg-surface-muted/30 p-4"
      onSubmit={(event) => {
        event.preventDefault();
        action.run(async () => {
          const cleaned = Object.fromEntries(
            Object.entries(config)
              .filter(([, v]) => v.trim() !== "")
              .map(([k, v]) => [k, k === "port" || k === "account_id" ? Number(v) : v]),
          );
          if (editing) {
            unwrap(
              await api.PATCH("/v1/tenants/{tenant_id}/connectors/{connector_id}", {
                params: { path: { tenant_id: tenantId, connector_id: editing.id } },
                body: { name, config: cleaned, secret: secret || null },
              }),
            );
          } else {
            unwrap(
              await api.POST("/v1/tenants/{tenant_id}/connectors", {
                params: { path: { tenant_id: tenantId } },
                body: { kind, name, config: cleaned, secret: secret || null },
              }),
            );
            setName("");
            setConfig({});
          }
          setSecret("");
          onDone();
        });
      }}
    >
      <h3 className="text-sm font-semibold">
        {editing ? t.editConnector.replace("{name}", editing.name) : t.newConnector}
      </h3>
      <div className="grid gap-3 md:grid-cols-3">
        <Field label={t.kind}>
          <select
            className={`${input} w-full`}
            value={kind}
            disabled={Boolean(editing)}
            onChange={(e) => {
              setKind(e.target.value as typeof kind);
              setConfig({});
            }}
          >
            <option value="airflow">{"Airflow"}</option>
            <option value="prefect">{"Prefect"}</option>
            <option value="dagster">{"Dagster"}</option>
            <option value="dbt_cloud">{"dbt Cloud"}</option>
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
          label={
            kind === "s3"
              ? t.s3SecretKey
              : kind === "postgres"
                ? t.password
                : kind === "airflow"
                  ? t.secretAirflow
                  : t.secretOrchestrator
          }
        >
          <input
            className={`${input} w-full`}
            type="password"
            autoComplete="off"
            placeholder={editing?.has_secret ? t.keepSecret : undefined}
            value={secret}
            onChange={(e) => setSecret(e.target.value)}
          />
        </Field>
      </div>
      <p className="text-xs text-muted">{editing ? t.editSecretHelp : t.secretHelp}</p>
      {kind === "s3" && <p className="text-xs text-muted">{t.s3Help}</p>}
      {ORCHESTRATOR_KINDS.has(kind) && kind !== "airflow" && (
        <p className="text-xs text-muted">{t[`${kind}Help` as "prefectHelp"]}</p>
      )}
      <div className="flex gap-2">
        <button type="submit" className={primary} disabled={action.busy}>
          {editing ? t.save : t.create}
        </button>
        {onCancel && (
          <button type="button" className={button} onClick={onCancel}>
            {t.cancel}
          </button>
        )}
      </div>
      {action.error !== null && <ActionError error={action.error} />}
    </form>
  );
}

