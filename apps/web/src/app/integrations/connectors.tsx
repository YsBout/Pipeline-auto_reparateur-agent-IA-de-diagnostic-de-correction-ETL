"use client";

import Link from "next/link";
import { useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { button, Card, ensureOk, Field, input, primary, quietDanger, useAction } from "@/components/forms";
import { CheckIcon } from "@/components/icons";
import { ActionError, ErrorBox } from "@/components/shell";
import { CardSkeleton } from "@/components/ui";
import { StateDot } from "@/components/wiring";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import { timeAgo } from "@/lib/charts";
import { formatDate, type Messages } from "@/lib/i18n";

// Connexion Git (F-06) : l'App GitHub s'installe chez GitHub, qui renvoie vers /git/github/callback.
// Les dépôts ouverts à l'App s'affichent ; la connexion se détache du tenant.
export function GitHub({ tenantId }: { tenantId: string }) {
  const { t, locale } = useApp();
  const action = useAction();
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useResource(
    () =>
      Promise.all([
        api.GET("/v1/tenants/{tenant_id}/git/connections", { params: { path } }).then(unwrap),
        api.GET("/v1/tenants/{tenant_id}/pipelines", { params: { path } }).then(unwrap),
        // Sans App configurée sur la plateforme, l'adresse d'installation n'existe pas.
        api
          .GET("/v1/tenants/{tenant_id}/git/github/install-url", { params: { path } })
          .then((r) => r.response.ok)
          .catch(() => false),
      ]),
    [tenantId],
  );
  if (error && !data) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  const [connections, pipelines, appReady] = data;
  const connection = connections.find((c) => c.provider === "github");
  const open = new Set((connection?.repositories ?? []).map((r) => r.toLowerCase()));
  const hosted = pipelines.filter((p) => p.repository?.includes("/"));
  const steps: [string, boolean][] = [
    [t.gitStepApp, appReady || Boolean(connection)],
    [t.gitStepInstalled, Boolean(connection)],
    [t.gitStepRepos, Boolean(connection) && hosted.length > 0 && hosted.every((p) => open.has(p.repository!.toLowerCase()))],
  ];
  const install = () =>
    action.run(async () => {
      const { url } = unwrap(await api.GET("/v1/tenants/{tenant_id}/git/github/install-url", { params: { path } }));
      window.location.assign(url);
    });

  return (
    <Card
      title="GitHub"
      description={
        connection
          ? `${t.githubConnectedAs.replace("{account}", connection.account_login)} · ${t.connectedSince.replace("{date}", formatDate(locale, connection.created_at))}`
          : t.githubHelp
      }
      actions={
        connection ? (
          <div className="flex items-center gap-2">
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
              className={quietDanger}
              disabled={action.busy}
              onClick={() => {
                if (!window.confirm(t.githubDisconnectConfirm)) return;
                action.run(async () => {
                  ensureOk(
                    await api.DELETE("/v1/tenants/{tenant_id}/git/connections/{provider}", {
                      params: { path: { ...path, provider: "github" } },
                    }),
                  );
                  reload();
                });
              }}
            >
              {t.disconnect}
            </button>
          </div>
        ) : undefined
      }
    >
      {!connection && (
        <>
          <ol className="space-y-2">
            {steps.map(([label, done], index) => (
              <li key={label} className="flex items-center gap-3 text-sm">
                <span
                  className={`grid size-6 place-items-center rounded-full border font-mono text-xs ${
                    done ? "border-transparent bg-emerald-500/15 text-emerald-700 dark:text-emerald-400" : "text-muted"
                  }`}
                >
                  {done ? <CheckIcon className="size-3.5" /> : index + 1}
                </span>
                <span className={done ? "" : "text-muted"}>{label}</span>
              </li>
            ))}
          </ol>
          <button type="button" className={primary} disabled={action.busy || !appReady} onClick={install}>
            {t.connectGithub}
          </button>
          {!appReady && <p className="text-xs text-muted">{t.gitAppMissing}</p>}
        </>
      )}
      {connection && <RepositoryMap connection={connection} pipelines={pipelines} onChange={install} busy={action.busy} />}
      {pipelines.some((p) => p.repository) && <AccessCheck tenantId={tenantId} />}
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

// Vérification à la demande : chaque dépôt lu comme l'agent le lit pendant un incident.
// Un dépôt illisible dit pourquoi (App non installée sur ce dépôt, dossier absent…).
function AccessCheck({ tenantId }: { tenantId: string }) {
  const { t, locale } = useApp();
  const action = useAction();
  const [checks, setChecks] = useState<Schemas["RepositoryCheck"][] | null>(null);
  const run = () =>
    action.run(async () => {
      setChecks(
        unwrap(await api.POST("/v1/tenants/{tenant_id}/git/check", { params: { path: { tenant_id: tenantId } } })),
      );
    });
  const seconds = (ms: number) =>
    ms < 1000 ? `${ms} ms` : `${new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(ms / 1000)} s`;
  return (
    <section className="space-y-2 border-t pt-4">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h3 className="text-sm font-medium">{t.repoCheckTitle}</h3>
          <p className="text-xs text-muted">
            {checks && checks.length > 0
              ? t.repoCheckedAt.replace(
                  "{time}",
                  new Intl.DateTimeFormat(locale, { timeStyle: "short" }).format(new Date(checks[0].checked_at)),
                )
              : t.repoCheckHelp}
          </p>
        </div>
        <button type="button" className={button} disabled={action.busy} onClick={run}>
          {action.busy ? t.repoChecking : checks ? t.repoCheckAgain : t.repoCheckRun}
        </button>
      </div>
      {checks && checks.length === 0 && <p className="text-sm text-muted">{t.repoCheckNone}</p>}
      {checks && checks.length > 0 && (
        <ul className="divide-y rounded-lg border text-sm">
          {checks.map((check) => {
            const warn = check.ok && check.models === 0;
            const facts = {
              "{branch}": check.branch ?? "",
              "{revision}": check.revision ?? "",
              "{files}": String(check.files),
              "{models}": String(check.models),
            };
            const summary = Object.entries(facts).reduce(
              (text, [key, value]) => text.replace(key, value),
              check.branch ? t.repoCheckSummary : t.repoCheckLocal,
            );
            return (
              <li key={check.pipeline_id} className="grid gap-1 px-4 py-2.5 sm:grid-cols-[minmax(0,14rem)_minmax(0,1fr)_auto] sm:items-baseline sm:gap-4">
                <span className="flex min-w-0 items-center gap-2">
                  <StateDot state={!check.ok ? "error" : warn ? "paused" : "ok"} />
                  <Link className="truncate font-medium hover:underline" href={`/pipelines/${check.pipeline_id}`}>
                    {check.pipeline_name}
                  </Link>
                </span>
                <span className="min-w-0 space-y-0.5">
                  <span className="block truncate font-mono text-xs">{check.repository}</span>
                  {check.ok ? (
                    <span className="block text-xs text-muted">{warn ? t.repoCheckNoModels : summary}</span>
                  ) : (
                    <span className="block break-words text-xs text-red-700 dark:text-red-400">{check.error}</span>
                  )}
                </span>
                <span className="text-xs tabular-nums text-muted">
                  {check.ok && seconds(check.duration_ms)}
                  {check.ok && check.duration_ms > 10_000 && ` · ${t.repoCheckSlow}`}
                </span>
              </li>
            );
          })}
        </ul>
      )}
      {action.error !== null && <ActionError error={action.error} />}
    </section>
  );
}

// Les dépôts vus des deux côtés : ouverts à l'App, attendus par un pipeline. Un dépôt attendu
// mais fermé vient en tête, en rouge : c'est lui qui donne « dépôt du pipeline introuvable ».
function RepositoryMap({
  connection,
  pipelines,
  onChange,
  busy,
}: {
  connection: Schemas["GitConnection"];
  pipelines: Schemas["Pipeline"][];
  onChange: () => void;
  busy: boolean;
}) {
  const { t } = useApp();
  if (connection.repositories == null) return <p className="text-sm text-muted">{t.repositoriesUnavailable}</p>;
  const byRepo = new Map<string, { name: string; open: boolean; pipelines: Schemas["Pipeline"][] }>();
  for (const name of connection.repositories) byRepo.set(name.toLowerCase(), { name, open: true, pipelines: [] });
  for (const pipeline of pipelines) {
    const repo = pipeline.repository?.trim();
    if (!repo || !repo.includes("/")) continue;
    const entry = byRepo.get(repo.toLowerCase()) ?? { name: repo, open: false, pipelines: [] };
    entry.pipelines.push(pipeline);
    byRepo.set(repo.toLowerCase(), entry);
  }
  const rank = (e: { open: boolean; pipelines: unknown[] }) => (!e.open ? 0 : e.pipelines.length > 0 ? 1 : 2);
  const rows = [...byRepo.values()].sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name));
  const withoutRepo = pipelines.filter((p) => !p.repository?.includes("/")).length;
  return (
    <section className="space-y-2">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h3 className="text-sm font-medium">{t.repoMapTitle}</h3>
          <p className="text-xs text-muted">{t.repoMapHelp}</p>
        </div>
        <button type="button" className={button} disabled={busy} onClick={onChange}>
          {t.changeGithubRepositories}
        </button>
      </div>
      {rows.length === 0 ? (
        <p className="rounded-lg border border-dashed px-4 py-3 text-sm text-muted">{t.noRepositories}</p>
      ) : (
        <ul className="divide-y rounded-lg border text-sm">
          {rows.map((row) => (
            <li key={row.name} className="grid gap-1 px-4 py-2.5 sm:grid-cols-[minmax(0,1fr)_10rem_minmax(0,1fr)] sm:items-center">
              <a
                className="truncate font-mono text-xs hover:underline"
                href={`https://github.com/${row.name}`}
                target="_blank"
                rel="noreferrer"
              >
                {row.name}
              </a>
              <span className={`flex items-center gap-2 text-xs ${row.open ? "text-muted" : "text-red-700 dark:text-red-400"}`}>
                <StateDot state={row.open ? "ok" : "error"} />
                {row.open ? t.repoOpen : t.repoClosed}
              </span>
              <span className="truncate text-xs text-muted">
                {row.pipelines.length === 0
                  ? t.noPipelineForRepo
                  : row.pipelines.map((p, index) => (
                      <span key={p.id}>
                        {index > 0 && ", "}
                        <Link className="text-foreground hover:underline" href={`/pipelines/${p.id}`}>
                          {p.name}
                        </Link>
                      </span>
                    ))}
              </span>
            </li>
          ))}
        </ul>
      )}
      {withoutRepo > 0 && (
        <p className="text-xs text-muted">
          {t.pipelinesWithoutRepo.replace("{n}", String(withoutRepo))}{" "}
          <Link className="text-brand hover:underline" href="/pipelines">
            {t.openPipelines}
          </Link>
        </p>
      )}
    </section>
  );
}

// Connecteurs scrutés dont on lit les runs ; leurs pipelines y sont rattachés (F-03, F-04).
const ORCHESTRATOR_KINDS = new Set<string>(["airflow", "prefect", "dagster", "dbt_cloud"]);

type Kind = Schemas["ConnectorCreate"]["kind"];
const KINDS: { kind: Kind; label: string; help: keyof Messages }[] = [
  { kind: "airflow", label: "Airflow", help: "kindAirflowHelp" },
  { kind: "prefect", label: "Prefect", help: "kindPrefectHelp" },
  { kind: "dagster", label: "Dagster", help: "kindDagsterHelp" },
  { kind: "dbt_cloud", label: "dbt Cloud", help: "kindDbtCloudHelp" },
  { kind: "postgres", label: "PostgreSQL", help: "kindPostgresHelp" },
  { kind: "s3", label: "S3", help: "kindS3Help" },
];
const KIND_LABELS = Object.fromEntries(KINDS.map((k) => [k.kind, k.label])) as Record<Kind, string>;

// Connecteurs rangés par rôle : d'où viennent les pannes (orchestrateurs, F-03), où l'agent
// lit les données (sources en lecture seule, F-07). Chacun dit son état, daté, et les
// pipelines qui s'en servent ; le rattachement se fait sur la fiche du pipeline.
export function Connectors({ tenantId }: { tenantId: string }) {
  const { t } = useApp();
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
  const [adding, setAdding] = useState<Kind | "choose" | null>(null);
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  const [connectors, pipelines] = data;
  const edited = connectors.find((c) => c.id === editing);
  const check = (id: string) =>
    api.POST("/v1/tenants/{tenant_id}/connectors/{connector_id}/check", {
      params: { path: { tenant_id: tenantId, connector_id: id } },
    });
  const usedBy = (id: string) => pipelines.filter((p) => p.connector_id === id || p.source_connector_id === id);
  const row = (connector: Schemas["Connector"]) => (
    <ConnectorRow
      key={connector.id}
      connector={connector}
      pipelines={usedBy(connector.id)}
      busy={action.busy}
      editing={editing === connector.id}
      onEdit={() => {
        setAdding(null);
        setEditing(editing === connector.id ? null : connector.id);
      }}
      onCheck={() =>
        action.run(async () => {
          unwrap(await check(connector.id));
          reload();
        })
      }
      onRemove={() =>
        action.run(async () => {
          ensureOk(
            await api.DELETE("/v1/tenants/{tenant_id}/connectors/{connector_id}", {
              params: { path: { tenant_id: tenantId, connector_id: connector.id } },
            }),
          );
          reload();
        })
      }
    />
  );
  const groups = [
    { title: t.groupOrchestrators, help: t.groupOrchestratorsHelp, items: connectors.filter((c) => ORCHESTRATOR_KINDS.has(c.kind)) },
    { title: t.groupSources, help: t.groupSourcesHelp, items: connectors.filter((c) => !ORCHESTRATOR_KINDS.has(c.kind)) },
  ];

  return (
    <Card
      title={t.connectors}
      actions={
        <div className="flex gap-2">
          {connectors.length > 0 && (
            <button
              type="button"
              className={button}
              disabled={action.busy}
              onClick={() =>
                action.run(async () => {
                  // L'un après l'autre : une sonde en échec n'empêche pas les suivantes.
                  for (const connector of connectors) await check(connector.id);
                  reload();
                })
              }
            >
              {t.checkAll}
            </button>
          )}
          {!adding && !edited && (
            <button type="button" className={button} onClick={() => setAdding("choose")}>
              {t.addConnector}
            </button>
          )}
        </div>
      }
    >
      {groups.map((group) => (
        <section key={group.title} className="space-y-2">
          <div>
            <h3 className="text-sm font-medium">{group.title}</h3>
            <p className="text-xs text-muted">{group.help}</p>
          </div>
          {group.items.length === 0 ? (
            <p className="rounded-lg border border-dashed px-4 py-3 text-sm text-muted">{t.noConnectorsInGroup}</p>
          ) : (
            <ul className="divide-y rounded-lg border">{group.items.map(row)}</ul>
          )}
        </section>
      ))}
      {edited && (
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
      )}
      {adding === "choose" && <KindPicker onPick={setAdding} onCancel={() => setAdding(null)} />}
      {adding && adding !== "choose" && (
        <ConnectorForm
          key={adding}
          tenantId={tenantId}
          initialKind={adding}
          onDone={() => {
            setAdding(null);
            reload();
          }}
          onCancel={() => setAdding(null)}
        />
      )}
      <p className="text-sm text-muted">
        {t.assignmentMoved}{" "}
        <Link className="font-medium text-brand hover:underline" href="/pipelines">
          {t.openPipelines}
        </Link>
      </p>
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

function ConnectorRow({
  connector,
  pipelines,
  busy,
  editing,
  onEdit,
  onCheck,
  onRemove,
}: {
  connector: Schemas["Connector"];
  pipelines: Schemas["Pipeline"][];
  busy: boolean;
  editing: boolean;
  onEdit: () => void;
  onCheck: () => void;
  onRemove: () => void;
}) {
  const { t, locale } = useApp();
  const intl = locale === "fr" ? "fr-FR" : "en-GB";
  const state = connector.health === "ok" ? "ok" : connector.health === "error" ? "error" : "unknown";
  return (
    <li className="flex flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
      <div className="min-w-48 flex-1 space-y-1">
        <p className="flex items-center gap-2">
          <StateDot state={state} />
          <span className="font-medium">{connector.name}</span>
          <span className="text-xs text-muted">{KIND_LABELS[connector.kind]}</span>
        </p>
        <p className="pl-4 text-xs text-muted">
          {connector.last_checked_at
            ? t.checkedAgo.replace("{ago}", timeAgo(connector.last_checked_at, intl))
            : t.neverChecked}
          {connector.last_error && (
            <span className="block break-words font-mono text-red-700 dark:text-red-400">{connector.last_error}</span>
          )}
        </p>
      </div>
      <p className="w-56 text-xs text-muted">
        {pipelines.length === 0 ? (
          t.unusedConnector
        ) : (
          <>
            {t.usedBy}{" "}
            {pipelines.map((p, index) => (
              <span key={p.id}>
                {index > 0 && ", "}
                <Link className="text-foreground hover:underline" href={`/pipelines/${p.id}`}>
                  {p.name}
                </Link>
              </span>
            ))}
          </>
        )}
      </p>
      <div className="flex items-center gap-2">
        <button type="button" className={button} disabled={busy} onClick={onCheck}>
          {t.check}
        </button>
        <button type="button" className={button} disabled={busy} aria-pressed={editing} onClick={onEdit}>
          {t.edit}
        </button>
        <button type="button" className={quietDanger} disabled={busy} onClick={onRemove}>
          {t.remove}
        </button>
      </div>
    </li>
  );
}

// Premier pas de l'ajout : le type, avec ce qu'il apporte ; ses seuls champs viennent ensuite.
function KindPicker({ onPick, onCancel }: { onPick: (kind: Kind) => void; onCancel: () => void }) {
  const { t } = useApp();
  return (
    <div className="space-y-3 rounded-lg border border-dashed p-4">
      <h3 className="text-sm font-medium">{t.chooseKind}</h3>
      {[KINDS.slice(0, 4), KINDS.slice(4)].map((group, index) => (
        <div key={index} className="space-y-1">
          <p className="text-xs text-muted">{index === 0 ? t.groupOrchestrators : t.groupSources}</p>
          <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
            {group.map(({ kind, label, help }) => (
              <button
                key={kind}
                type="button"
                onClick={() => onPick(kind)}
                className="rounded-lg border px-3 py-2.5 text-left transition-colors hover:border-zinc-400 hover:bg-surface-muted/60 dark:hover:border-zinc-500"
              >
                <span className="block text-sm font-medium">{label}</span>
                <span className="block text-xs text-muted">{t[help]}</span>
              </button>
            ))}
          </div>
        </div>
      ))}
      <button type="button" className={button} onClick={onCancel}>
        {t.cancel}
      </button>
    </div>
  );
}

// Pipeline déclaré à la main : un connecteur d'orchestrateur ne scrute que les pipelines qui
// lui sont rattachés (le webhook, lui, crée le pipeline au premier échec reçu).
// Ce que l'orchestrateur appelle un pipeline, avec un exemple : un libellé court par type.
const EXTERNAL_ID: Record<Schemas["PipelineCreate"]["orchestrator"], [keyof Messages, string]> = {
  airflow: ["extIdAirflow", "jaffle_shop_dbt"],
  prefect: ["extIdPrefect", "jaffle-shop/production"],
  dagster: ["extIdDagster", "jaffle_shop_job"],
  dbt: ["extIdDbt", "70403103929438"],
  webhook: ["extIdWebhook", "jaffle_shop"],
};

export function NewPipeline({ tenantId, onCreated }: { tenantId: string; onCreated: () => void }) {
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
      <div className="grid items-end gap-3 md:grid-cols-4">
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
        <Field label={t[EXTERNAL_ID[form.orchestrator][0]]}>
          <input
            className={`${input} w-full`}
            required
            placeholder={EXTERNAL_ID[form.orchestrator][1]}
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
  initialKind,
  onDone,
  onCancel,
}: {
  tenantId: string;
  editing?: Schemas["Connector"];
  initialKind?: Kind;
  onDone: () => void;
  onCancel?: () => void;
}) {
  const { t } = useApp();
  // Le type est choisi avant le formulaire (ou fixé, pour une modification).
  const kind: Kind = editing?.kind ?? initialKind ?? "airflow";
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
  const fields: [string, string, string, string[][]?][] =
    kind === "airflow"
      ? [
          ["base_url", t.baseUrl, "https://airflow.exemple.fr"],
          ["api_version", t.apiVersion, "v1", [["v1", "v1"], ["v2", "v2"]]],
          ["auth", t.authMode, "basic", [["basic", t.authPassword], ["bearer", t.authToken]]],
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
            ["sslmode", "SSL", "require", ["disable", "prefer", "require", "verify-ca", "verify-full"].map((m) => [m, m])],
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
      <h3 className="text-sm font-medium">
        {editing ? t.editConnector.replace("{name}", editing.name) : `${t.newConnector} · ${KIND_LABELS[kind]}`}
      </h3>
      <div className="grid gap-3 md:grid-cols-3">
        <Field label={t.tenantName}>
          <input className={`${input} w-full`} required value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        {fields.map(([key, label, placeholder, choices]) => (
          <Field key={key} label={label}>
            {choices ? (
              <select
                className={`${input} w-full`}
                value={config[key] ?? placeholder}
                onChange={(e) => setConfig({ ...config, [key]: e.target.value })}
              >
                {choices.map(([value, text]) => (
                  <option key={value} value={value}>
                    {text}
                  </option>
                ))}
              </select>
            ) : (
              <input
                className={`${input} w-full`}
                placeholder={placeholder}
                value={config[key] ?? ""}
                onChange={(e) => setConfig({ ...config, [key]: e.target.value })}
              />
            )}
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

