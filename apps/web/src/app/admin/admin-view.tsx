"use client";

import { useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { button, Card, danger, DataTable, ensureOk, input, primary, td, th, thead, tr, useAction } from "@/components/forms";
import { DatabaseIcon, PauseIcon, SlidersIcon, UsersIcon, WrenchIcon } from "@/components/icons";
import { ActionError, AppShell, ErrorBox } from "@/components/shell";
import { Badge, CardSkeleton, PageHeader, type TabItem, Tabs } from "@/components/ui";
import { accessToken } from "@/lib/auth";
import { api, API_URL, ApiError, errorMessage, type Schemas, unwrap } from "@/lib/api/client";
import { formatDate, formatPercent } from "@/lib/i18n";
import { Bench } from "./bench";
import { Scim } from "./scim";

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
      { id: "agent", label: t.tabAgent, icon: PauseIcon, content: <AgentAndPipelines membership={membership} /> },
      { id: "policy", label: t.tabPolicy, icon: SlidersIcon, content: <PolicyForm tenantId={tenantId} /> },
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
          <CustomRoles membership={membership} />
          <Scim tenantId={tenantId} />
        </>
      ),
    });
  }
  if (can("diagnostics:run")) {
    tabs.push({ id: "bench", label: t.tabBench, icon: WrenchIcon, content: <Bench tenantId={tenantId} /> });
  }
  if (can("data:export") || can("tenant:delete")) {
    tabs.push({
      id: "data",
      label: t.tabData,
      icon: DatabaseIcon,
      content: (
        <TenantData membership={membership} canExport={can("data:export")} canDelete={can("tenant:delete")} />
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

// Arrêt d'urgence (F-27) et niveau d'autonomie par pipeline (F-26).
function AgentAndPipelines({ membership }: { membership: Membership }) {
  const { t, reloadMe } = useApp();
  const tenantId = membership.tenant.id;
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useResource(
    () => api.GET("/v1/tenants/{tenant_id}/pipelines", { params: { path } }).then(unwrap),
    [tenantId],
  );
  const action = useAction();
  const paused = membership.tenant.agent_paused;

  const update = (pipelineId: string, body: Schemas["PipelineUpdate"]) =>
    action.run(async () => {
      unwrap(
        await api.PATCH("/v1/tenants/{tenant_id}/pipelines/{pipeline_id}", {
          params: { path: { tenant_id: tenantId, pipeline_id: pipelineId } },
          body,
        }),
      );
      reload();
    });

  return (
    <Card title={t.agentAndPipelines}>
      <div
        className={`flex flex-wrap items-center gap-3 rounded-lg border p-4 text-sm ${
          paused
            ? "border-amber-200 bg-amber-50 dark:border-amber-900 dark:bg-amber-950/40"
            : "bg-surface-muted/40"
        }`}
      >
        <span className="flex-1">
          {t.tenantAgent} :{" "}
          <Badge tone={paused ? "warning" : "good"} dot>
            {paused ? t.paused : t.active}
          </Badge>
          <span className="mt-1 block text-xs text-muted">{t.emergencyStopHelp}</span>
        </span>
        <button
          type="button"
          disabled={action.busy}
          className={paused ? primary : danger}
          onClick={() =>
            action.run(async () => {
              ensureOk(
                await api.PUT("/v1/tenants/{tenant_id}/agent", {
                  params: { path },
                  body: { paused: !paused },
                }),
              );
              reloadMe();
            })
          }
        >
          {paused ? t.resumeAgent : t.pauseAgent}
        </button>
      </div>
      {error && <ErrorBox message={error} onRetry={reload} />}
      {data && data.length === 0 && <p className="text-sm text-muted">{t.noPipelines}</p>}
      {data && data.length > 0 && (
        <DataTable>
          <thead className={thead}>
            <tr>
              <th className={th}>{t.pipeline}</th>
              <th className={th}>{t.autonomy}</th>
              <th className={th}>{t.status}</th>
              <th className={th} />
            </tr>
          </thead>
          <tbody>
            {data.map((pipeline) => (
              <tr key={pipeline.id} className={tr}>
                <td className={td}>
                  {pipeline.name}{" "}
                  <span className="ml-2 text-xs text-muted">{pipeline.orchestrator}</span>
                </td>
                <td className={td}>
                  <select
                    className={input}
                    value={pipeline.autonomy_level}
                    disabled={action.busy}
                    onChange={(e) => update(pipeline.id, { autonomy_level: Number(e.target.value) as 0 | 1 })}
                  >
                    <option value={0}>{t.autonomy0}</option>
                    <option value={1}>{t.autonomy1}</option>
                  </select>
                </td>
                <td className={td}>
                  <Badge tone={pipeline.agent_paused ? "warning" : "good"} dot>
                    {pipeline.agent_paused ? t.paused : t.active}
                  </Badge>
                </td>
                <td className={`${td} text-right`}>
                  <button
                    type="button"
                    className={button}
                    disabled={action.busy}
                    onClick={() => update(pipeline.id, { agent_paused: !pipeline.agent_paused })}
                  >
                    {pipeline.agent_paused ? t.resumePipeline : t.pausePipeline}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      )}
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

function PolicyForm({ tenantId }: { tenantId: string }) {
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useResource(
    () => api.GET("/v1/tenants/{tenant_id}/policy", { params: { path } }).then(unwrap),
    [tenantId],
  );
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  return <PolicyFields key={tenantId} tenantId={tenantId} policy={data} />;
}

function PolicyFields({ tenantId, policy }: { tenantId: string; policy: Schemas["Policy"] }) {
  const { t, locale } = useApp();
  const [draft, setDraft] = useState(policy);
  const [columns, setColumns] = useState((policy.sensitive_columns ?? []).join("\n"));
  const action = useAction();
  const number = (key: keyof Schemas["Policy"], label: string, step = "1", min = 0, max?: number) => (
    <label className="flex items-center justify-between gap-3 text-sm">
      <span>{label}</span>
      <input
        className={`${input} w-28 text-right`}
        type="number"
        step={step}
        min={min}
        max={max}
        value={Number(draft[key])}
        onChange={(e) => setDraft({ ...draft, [key]: Number(e.target.value) })}
      />
    </label>
  );
  // Limite facultative : un champ vide la retire (null).
  const optional = (key: "incident_token_budget" | "validation_reminder_hours", label: string, min: number, max: number) => (
    <label className="flex items-center justify-between gap-3 text-sm">
      <span>{label}</span>
      <input
        className={`${input} w-28 text-right`}
        type="number"
        min={min}
        max={max}
        placeholder={t.noLimit}
        value={draft[key] ?? ""}
        onChange={(e) => setDraft({ ...draft, [key]: e.target.value === "" ? null : Number(e.target.value) })}
      />
    </label>
  );
  return (
    <Card title={t.policy}>
      <form
        className="max-w-2xl space-y-3"
        onSubmit={(event) => {
          event.preventDefault();
          action.run(async () => {
            const saved = unwrap(
              await api.PUT("/v1/tenants/{tenant_id}/policy", {
                params: { path: { tenant_id: tenantId } },
                body: {
                  ...draft,
                  sensitive_columns: columns.split("\n").map((c) => c.trim()).filter(Boolean),
                },
              }),
            );
            // La politique enregistrée (colonnes normalisées) remplace la saisie.
            setDraft(saved);
            setColumns((saved.sensitive_columns ?? []).join("\n"));
          });
        }}
      >
        <label className="flex items-center justify-between gap-3 text-sm">
          <span>{t.agentEngine}</span>
          <select
            className={input}
            value={draft.agent_engine ?? "state_graph"}
            onChange={(e) =>
              setDraft({ ...draft, agent_engine: e.target.value as Schemas["Policy"]["agent_engine"] })
            }
          >
            <option value="state_graph">{t.agentEngineStateGraph}</option>
            <option value="llm">{t.agentEngineLlm}</option>
          </select>
        </label>
        <p className="text-xs text-muted">{t.agentEngineHelp}</p>
        {number("min_fix_confidence", t.minFixConfidence, "0.05", 0, 1)}
        {number("max_changed_files", t.maxChangedFiles, "1", 1, 100)}
        {number("runs_retention_days", t.runsRetention, "1", 1, 90)}
        {number("samples_retention_days", t.samplesRetention, "1", 1, 30)}
        {number("incidents_retention_days", t.incidentsRetention, "1", 30, 730)}
        {optional("incident_token_budget", t.incidentTokenBudget, 1000, 10_000_000)}
        {number("incident_max_minutes", t.incidentMaxMinutes, "1", 1, 1440)}
        {optional("validation_reminder_hours", t.validationReminderHours, 1, 168)}
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={Boolean(draft.keep_samples)}
            onChange={(e) => setDraft({ ...draft, keep_samples: e.target.checked })}
          />
          {t.keepSamples}
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={Boolean(draft.four_eyes)}
            onChange={(e) => setDraft({ ...draft, four_eyes: e.target.checked })}
          />
          {t.fourEyes}
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={Boolean(draft.require_mfa)}
            onChange={(e) => setDraft({ ...draft, require_mfa: e.target.checked })}
          />
          {t.requireMfa}
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={Boolean(draft.require_sso)}
            onChange={(e) => setDraft({ ...draft, require_sso: e.target.checked })}
          />
          {t.requireSso}
        </label>
        <label className="flex items-center justify-between gap-3 text-sm">
          <span>{t.dualApproval}</span>
          <select
            className={input}
            value={draft.dual_approval_risk ?? ""}
            onChange={(e) =>
              setDraft({
                ...draft,
                dual_approval_risk: (e.target.value || null) as Schemas["Policy"]["dual_approval_risk"],
              })
            }
          >
            <option value="high">{t.dualApprovalHigh}</option>
            <option value="medium">{t.dualApprovalMedium}</option>
            <option value="low">{t.dualApprovalLow}</option>
            <option value="">{t.dualApprovalNever}</option>
          </select>
        </label>
        <label className="flex items-center justify-between gap-3 text-sm">
          <span>{t.reuseSimilarity}</span>
          <select
            className={input}
            value={draft.reuse_min_similarity == null ? "" : String(draft.reuse_min_similarity)}
            onChange={(e) =>
              setDraft({
                ...draft,
                reuse_min_similarity: e.target.value === "" ? null : Number(e.target.value),
              })
            }
          >
            {["1", "0.95", "0.9", "0.85", "0.8"].map((value) => (
              <option key={value} value={value}>
                {formatPercent(locale, Number(value))}
              </option>
            ))}
            <option value="">{t.reuseNever}</option>
          </select>
        </label>
        <label className="block space-y-1 text-sm">
          <span>{t.sensitiveColumns}</span>
          <textarea
            className={`${input} w-full font-mono`}
            rows={4}
            value={columns}
            onChange={(e) => setColumns(e.target.value)}
          />
        </label>
        <div className="flex items-center gap-3">
          <button type="submit" className={primary} disabled={action.busy}>
            {t.save}
          </button>
          {action.done && <span className="text-sm text-emerald-700 dark:text-emerald-300">{t.saved}</span>}
        </div>
        {action.error !== null && <ActionError error={action.error} />}
      </form>
    </Card>
  );
}

function Members({ tenantId }: { tenantId: string }) {
  const { t, locale, me } = useApp();
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useResource(
    () =>
      Promise.all([
        api.GET("/v1/tenants/{tenant_id}/members", { params: { path } }).then(unwrap),
        api.GET("/v1/tenants/{tenant_id}/roles", { params: { path } }).then(unwrap),
      ]),
    [tenantId],
  );
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("validator");
  const [link, setLink] = useState<string | null>(null);
  const [emailed, setEmailed] = useState<string | null>(null);
  const action = useAction();
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  const [members, roles] = data;

  const changeRole = (userId: string, value: string) =>
    action.run(async () => {
      unwrap(
        await api.PATCH("/v1/tenants/{tenant_id}/members/{user_id}", {
          params: { path: { tenant_id: tenantId, user_id: userId } },
          body: { role: value },
        }),
      );
      reload();
    });

  return (
    <Card title={t.members}>
      <DataTable>
        <thead className={thead}>
          <tr>
            <th className={th}>{t.email}</th>
            <th className={th}>{t.role}</th>
            <th className={th}>{t.joinedAt}</th>
            <th className={th} />
          </tr>
        </thead>
        <tbody>
          {members.map((member) => {
            const self = member.user.id === me?.user.id;
            return (
              <tr key={member.user.id} className={tr}>
                <td className={td}>{member.user.email}</td>
                <td className={td}>
                  <select
                    className={input}
                    value={member.role_key}
                    disabled={self || action.busy}
                    onChange={(e) => changeRole(member.user.id, e.target.value)}
                  >
                    {roles.map((r) => (
                      <option key={r.key} value={r.key}>
                        {r.name}
                      </option>
                    ))}
                  </select>
                </td>
                <td className={td}>{formatDate(locale, member.joined_at)}</td>
                <td className={`${td} text-right`}>
                  {!self && (
                    <button
                      type="button"
                      className={button}
                      disabled={action.busy}
                      onClick={() =>
                        action.run(async () => {
                          ensureOk(
                            await api.DELETE("/v1/tenants/{tenant_id}/members/{user_id}", {
                              params: { path: { tenant_id: tenantId, user_id: member.user.id } },
                            }),
                          );
                          reload();
                        })
                      }
                    >
                      {t.remove}
                    </button>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </DataTable>
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          action.run(async () => {
            const created = unwrap(
              await api.POST("/v1/tenants/{tenant_id}/invitations", {
                params: { path },
                body: { email, role },
              }),
            );
            // Le jeton voyage dans le fragment de l'URL : il n'apparaît dans aucun journal serveur.
            setLink(`${window.location.origin}/invitations/accept#token=${encodeURIComponent(created.token)}`);
            setEmailed(created.emailed ? created.invitation.email : null);
            setEmail("");
          });
        }}
      >
        <label className="space-y-1 text-sm">
          <span className="block">{t.email}</span>
          <input
            className={input}
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </label>
        <label className="space-y-1 text-sm">
          <span className="block">{t.role}</span>
          <select className={input} value={role} onChange={(e) => setRole(e.target.value)}>
            {roles
              .filter((r) => r.key !== "owner")
              .map((r) => (
                <option key={r.key} value={r.key}>
                  {r.name}
                </option>
              ))}
          </select>
        </label>
        <button type="submit" className={primary} disabled={action.busy}>
          {t.invite}
        </button>
      </form>
      {emailed && <p className="text-sm text-emerald-700 dark:text-emerald-300">{t.invitationEmailed} {emailed}</p>}
      {link && (
        <div className="space-y-1 text-sm">
          <p>{t.inviteLink}</p>
          <input readOnly className={`${input} w-full font-mono text-xs`} value={link} onFocus={(e) => e.target.select()} />
        </div>
      )}
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

function TenantData({
  membership,
  canExport,
  canDelete,
}: {
  membership: Membership;
  canExport: boolean;
  canDelete: boolean;
}) {
  const { t, locale, reloadMe } = useApp();
  const tenant = membership.tenant;
  const path = { tenant_id: tenant.id };
  const [confirm, setConfirm] = useState("");
  const action = useAction();

  // Téléchargement authentifié : le jeton ne peut pas passer par un simple lien.
  const exportData = () =>
    action.run(async () => {
      const token = await accessToken();
      const response = await fetch(`${API_URL}/v1/tenants/${tenant.id}/data-export`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!response.ok) {
        const body = await response.json().catch(() => undefined);
        throw new ApiError(response.status, errorMessage(body, response.status));
      }
      const url = URL.createObjectURL(await response.blob());
      const anchor = Object.assign(document.createElement("a"), {
        href: url,
        download: `autorepair-${tenant.slug}.ndjson`,
      });
      anchor.click();
      URL.revokeObjectURL(url);
    });

  return (
    <Card title={t.tenantData}>
      {canExport && (
        <div className="space-y-1">
          <button type="button" className={button} disabled={action.busy} onClick={exportData}>
            {t.exportData}
          </button>
          <p className="text-xs text-muted">{t.exportHelp}</p>
        </div>
      )}
      {canDelete &&
        (tenant.deletion_scheduled_for ? (
          <div className="space-y-2 text-sm">
            <p className="text-red-700 dark:text-red-300">
              {t.deletionScheduled} {formatDate(locale, tenant.deletion_scheduled_for)}
            </p>
            <button
              type="button"
              className={button}
              disabled={action.busy}
              onClick={() =>
                action.run(async () => {
                  ensureOk(await api.DELETE("/v1/tenants/{tenant_id}/deletion", { params: { path } }));
                  reloadMe();
                })
              }
            >
              {t.cancelDeletion}
            </button>
          </div>
        ) : (
          <form
            className="space-y-2 text-sm"
            onSubmit={(event) => {
              event.preventDefault();
              action.run(async () => {
                unwrap(
                  await api.POST("/v1/tenants/{tenant_id}/deletion", {
                    params: { path },
                    body: { confirm_slug: confirm },
                  }),
                );
                reloadMe();
              });
            }}
          >
            <p>
              {t.deleteHelp} <code className="font-mono">{tenant.slug}</code>
            </p>
            <div className="flex gap-2">
              <input className={input} value={confirm} onChange={(e) => setConfirm(e.target.value)} />
              <button
                type="submit"
                disabled={action.busy || confirm !== tenant.slug}
                className={danger}
              >
                {t.deleteTenant}
              </button>
            </div>
          </form>
        ))}
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

// Rôles personnalisés (F-01) : composés parmi ses propres permissions, sans celles du seul
// propriétaire ; un rôle encore attribué ne se supprime pas.
function CustomRoles({ membership }: { membership: Membership }) {
  const { t } = useApp();
  const tenantId = membership.tenant.id;
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useResource(
    () =>
      Promise.all([
        api.GET("/v1/tenants/{tenant_id}/roles", { params: { path } }).then(unwrap),
        api.GET("/v1/tenants/{tenant_id}/permissions", { params: { path } }).then(unwrap),
      ]),
    [tenantId],
  );
  const [key, setKey] = useState("");
  const [name, setName] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  const action = useAction();
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  const [roles, permissions] = data;
  const own = new Set<string>(membership.permissions);
  const grantable = permissions.filter((p) => !p.owner_only && own.has(p.key));

  return (
    <Card title={t.customRoles}>
      <ul className="space-y-2 text-sm">
        {roles
          .filter((role) => !role.builtin)
          .map((role) => (
            <li key={role.key} className="flex flex-wrap items-center gap-2 border-t pt-2">
              <span className="font-medium">{role.name}</span>
              <span className="font-mono text-xs text-muted">{role.key}</span>
              <span className="text-xs text-muted">{role.permissions.join(", ")}</span>
              <button
                type="button"
                className={`${button} ml-auto`}
                disabled={action.busy}
                onClick={() =>
                  action.run(async () => {
                    ensureOk(
                      await api.DELETE("/v1/tenants/{tenant_id}/roles/{role_key}", {
                        params: { path: { tenant_id: tenantId, role_key: role.key } },
                      }),
                    );
                    reload();
                  })
                }
              >
                {t.remove}
              </button>
            </li>
          ))}
      </ul>
      <form
        className="space-y-3 rounded-lg border border-dashed bg-surface-muted/30 p-4"
        onSubmit={(event) => {
          event.preventDefault();
          action.run(async () => {
            unwrap(
              await api.POST("/v1/tenants/{tenant_id}/roles", {
                params: { path },
                body: { key, name, permissions: chosen as Schemas["RoleCreate"]["permissions"] },
              }),
            );
            setKey("");
            setName("");
            setChosen([]);
            reload();
          });
        }}
      >
        <h3 className="text-sm font-semibold">{t.newRole}</h3>
        <div className="flex flex-wrap gap-3">
          <label className="space-y-1 text-sm">
            <span className="block">{t.tenantName}</span>
            <input className={input} required value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <label className="space-y-1 text-sm">
            <span className="block">{t.roleKey}</span>
            <input
              className={`${input} font-mono`}
              required
              pattern="[a-z][a-z0-9_]{1,40}"
              value={key}
              onChange={(e) => setKey(e.target.value)}
            />
          </label>
        </div>
        <fieldset className="flex flex-wrap gap-3 text-sm">
          <legend className="mb-1 text-muted">{t.permissions}</legend>
          {grantable.map((p) => (
            <label key={p.key} className="flex items-center gap-1 font-mono text-xs">
              <input
                type="checkbox"
                checked={chosen.includes(p.key)}
                onChange={(e) =>
                  setChosen(e.target.checked ? [...chosen, p.key] : chosen.filter((k) => k !== p.key))
                }
              />
              {p.key}
            </label>
          ))}
        </fieldset>
        <button type="submit" className={primary} disabled={action.busy}>
          {t.create}
        </button>
      </form>
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}
