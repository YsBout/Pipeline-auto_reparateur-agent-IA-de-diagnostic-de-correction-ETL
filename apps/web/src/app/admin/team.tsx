"use client";

import { Fragment, useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { button, Card, ensureOk, input, primary, quietDanger, useAction } from "@/components/forms";
import { CheckIcon } from "@/components/icons";
import { ActionError, ErrorBox } from "@/components/shell";
import { Badge, CardSkeleton } from "@/components/ui";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import { formatDate, type Messages } from "@/lib/i18n";

type Permission = Schemas["Permission"];
type Membership = Schemas["TenantMembership"];

// Les permissions rangées par famille, dans l'ordre où on les découvre en utilisant le produit.
const FAMILIES: { label: keyof Messages; keys: Permission[] }[] = [
  {
    label: "famIncidents",
    keys: ["incidents:read", "metrics:read", "diagnostics:run", "fixes:approve", "events:ingest"],
  },
  { label: "famIntegrations", keys: ["connectors:manage", "llm:manage"] },
  { label: "famTeam", keys: ["policies:manage", "users:manage"] },
  { label: "famData", keys: ["audit:read", "audit:export", "data:export", "tenant:delete"] },
];

export function permissionLabel(t: Messages, key: Permission): string {
  return t[`perm_${key.replace(":", "_")}` as keyof Messages] ?? key;
}

function initials(user: Schemas["User"]): string {
  const source = user.display_name?.trim() || user.email.split("@")[0];
  const parts = source.split(/[\s._-]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts[1]?.[0] ?? "")).toUpperCase() || "?";
}

// Membres : l'invitation d'abord, puis chacun avec ses initiales, son rôle et sa date d'arrivée.
export function Members({ tenantId }: { tenantId: string }) {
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
  const [inviting, setInviting] = useState(false);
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
    <Card
      title={t.members}
      actions={
        !inviting && (
          <button type="button" className={primary} onClick={() => setInviting(true)}>
            {t.inviteSomeone}
          </button>
        )
      }
    >
      {inviting && (
        <form
          className="flex flex-wrap items-end gap-2 rounded-lg border bg-surface-muted/40 p-4"
          onSubmit={(event) => {
            event.preventDefault();
            action.run(async () => {
              const created = unwrap(
                await api.POST("/v1/tenants/{tenant_id}/invitations", { params: { path }, body: { email, role } }),
              );
              // Le jeton voyage dans le fragment de l'URL : il n'apparaît dans aucun journal serveur.
              setLink(`${window.location.origin}/invitations/accept#token=${encodeURIComponent(created.token)}`);
              setEmailed(created.emailed ? created.invitation.email : null);
              setEmail("");
            });
          }}
        >
          <label className="min-w-56 flex-1 space-y-1 text-sm">
            <span className="block">{t.email}</span>
            <input className={`${input} w-full`} type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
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
          <button type="button" className={button} onClick={() => setInviting(false)}>
            {t.cancel}
          </button>
          {emailed && <p className="w-full text-sm text-emerald-700 dark:text-emerald-300">{t.invitationEmailed} {emailed}</p>}
          {link && (
            <div className="w-full space-y-1 text-sm">
              <p>{t.inviteLink}</p>
              <CopyField value={link} />
            </div>
          )}
        </form>
      )}
      <ul className="divide-y">
        {members.map((member) => {
          const self = member.user.id === me?.user.id;
          const suspended = member.disabled_at != null;
          const name = member.user.display_name || member.user.email;
          return (
            <li key={member.user.id} className="flex flex-wrap items-center gap-3 py-3 first:pt-0 last:pb-0">
              <span
                className="grid size-8 shrink-0 place-items-center rounded-full bg-surface-muted text-xs font-medium text-muted"
                aria-hidden="true"
              >
                {initials(member.user)}
              </span>
              <span className="min-w-0 flex-1">
                <span className={`flex items-center gap-2 truncate text-sm ${suspended ? "text-muted" : ""}`}>
                  {name}
                  {self && <span className="text-muted">· {t.memberYou}</span>}
                  {suspended && (
                    <Badge tone="warning" dot>
                      {t.memberSuspended}
                    </Badge>
                  )}
                </span>
                <span className="block truncate text-xs text-muted">
                  {member.user.display_name ? `${member.user.email} · ` : ""}
                  {t.joinedAt} {formatDate(locale, member.joined_at)}
                </span>
              </span>
              <select
                className={input}
                aria-label={t.role}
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
              {!self && (
                <button
                  type="button"
                  className={button}
                  disabled={action.busy}
                  onClick={() => {
                    if (!suspended && !window.confirm(t.memberSuspendConfirm.replace("{name}", name))) return;
                    action.run(async () => {
                      ensureOk(
                        await api.PUT("/v1/tenants/{tenant_id}/members/{user_id}/status", {
                          params: { path: { tenant_id: tenantId, user_id: member.user.id } },
                          body: { disabled: !suspended },
                        }),
                      );
                      reload();
                    });
                  }}
                >
                  {suspended ? t.memberReactivate : t.memberSuspend}
                </button>
              )}
              <span className="w-16 text-right">
                {!self && (
                  <button
                    type="button"
                    className={quietDanger}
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
              </span>
            </li>
          );
        })}
      </ul>
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

// Qui peut quoi : une ligne par permission, une colonne par rôle. Les rôles personnalisés
// se créent dans la même grille, en cochant parmi ses propres permissions.
export function AccessMatrix({ membership }: { membership: Membership }) {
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
  const [creating, setCreating] = useState(false);
  const [key, setKey] = useState("");
  const [name, setName] = useState("");
  const [chosen, setChosen] = useState<Permission[]>([]);
  const action = useAction();
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  const [roles, permissions] = data;
  const own = new Set<string>(membership.permissions);
  const info = new Map(permissions.map((p) => [p.key, p]));
  const grantable = (p: Permission) => !info.get(p)?.owner_only && own.has(p);
  const known = new Set(FAMILIES.flatMap((f) => f.keys));
  const families = [...FAMILIES];
  const others = permissions.map((p) => p.key).filter((k) => !known.has(k));
  if (others.length) families.push({ label: "famData", keys: others });

  const create = () =>
    action.run(async () => {
      unwrap(await api.POST("/v1/tenants/{tenant_id}/roles", { params: { path }, body: { key, name, permissions: chosen } }));
      setKey("");
      setName("");
      setChosen([]);
      setCreating(false);
      reload();
    });

  return (
    <Card
      title={t.whoCanDo}
      description={t.whoCanDoHelp}
      actions={
        !creating && (
          <button type="button" className={button} onClick={() => setCreating(true)}>
            {t.newRole}
          </button>
        )
      }
    >
      <form
        className="overflow-x-auto"
        onSubmit={(event) => {
          event.preventDefault();
          create();
        }}
      >
        <table className="w-full text-sm">
          <thead>
            <tr className="align-bottom">
              <th className="py-2 pr-3 text-left font-medium" />
              {roles.map((role) => (
                <th key={role.key} className="min-w-24 px-2 py-2 text-center font-medium">
                  <span className="block">{role.name}</span>
                  {role.builtin ? (
                    <span className="block text-xs font-normal text-muted">{t.builtinRole}</span>
                  ) : (
                    <button
                      type="button"
                      className={`${quietDanger} text-xs`}
                      disabled={action.busy}
                      aria-label={t.deleteRole.replace("{name}", role.name)}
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
                  )}
                </th>
              ))}
              {creating && (
                <th className="min-w-40 px-2 py-2 text-left font-medium">
                  <input
                    className={`${input} w-full`}
                    required
                    placeholder={t.roleName}
                    aria-label={t.roleName}
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                  />
                  <input
                    className={`${input} mt-1 w-full font-mono text-xs`}
                    required
                    pattern="[a-z][a-z0-9_]{1,40}"
                    placeholder="analyste"
                    aria-label={t.roleKey}
                    title={t.roleKey}
                    value={key}
                    onChange={(e) => setKey(e.target.value)}
                  />
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            {families.map((family, index) => (
              <Fragment key={`${family.label}-${index}`}>
                <tr>
                  <th colSpan={roles.length + 2} className="pb-1 pt-4 text-left text-xs font-medium text-muted">
                    {t[family.label]}
                  </th>
                </tr>
                {family.keys
                  .filter((k) => info.has(k))
                  .map((permission) => (
                    <tr key={permission} className="border-t">
                      <td className="py-2 pr-3">
                        {permissionLabel(t, permission)}
                        {info.get(permission)?.owner_only && (
                          <span className="ml-2 text-xs text-muted">{t.ownerOnlyPerm}</span>
                        )}
                      </td>
                      {roles.map((role) => (
                        <td key={role.key} className="px-2 py-2 text-center">
                          {role.permissions.includes(permission) ? (
                            <CheckIcon className="mx-auto size-4" aria-label={permission} />
                          ) : (
                            <span className="text-[var(--neutral-1)]" aria-hidden="true">
                              ·
                            </span>
                          )}
                        </td>
                      ))}
                      {creating && (
                        <td className="px-2 py-2">
                          <input
                            type="checkbox"
                            className="size-4 accent-[var(--brand)]"
                            aria-label={permissionLabel(t, permission)}
                            disabled={!grantable(permission)}
                            checked={chosen.includes(permission)}
                            onChange={(e) =>
                              setChosen(e.target.checked ? [...chosen, permission] : chosen.filter((k) => k !== permission))
                            }
                          />
                        </td>
                      )}
                    </tr>
                  ))}
              </Fragment>
            ))}
          </tbody>
        </table>
        {creating && (
          <div className="mt-4 flex flex-wrap items-center gap-2">
            <span className="flex-1 text-xs text-muted">{t.permissions}</span>
            <button type="button" className={button} onClick={() => setCreating(false)}>
              {t.cancel}
            </button>
            <button type="submit" className={primary} disabled={action.busy || chosen.length === 0}>
              {t.create}
            </button>
          </div>
        )}
      </form>
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

// Comptes de service (F-01) : des identités sans personne derrière, chacune avec ses clés.
// Une clé n'est montrée qu'une fois, à sa création.
export function ServiceAccounts({ membership }: { membership: Membership }) {
  const { t, locale } = useApp();
  const tenantId = membership.tenant.id;
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useResource(async () => {
    const accounts = unwrap(await api.GET("/v1/tenants/{tenant_id}/service-accounts", { params: { path } }));
    const keys = await Promise.all(
      accounts.map((account) =>
        api
          .GET("/v1/tenants/{tenant_id}/service-accounts/{service_account_id}/keys", {
            params: { path: { tenant_id: tenantId, service_account_id: account.id } },
          })
          .then(unwrap),
      ),
    );
    return accounts.map((account, index) => ({ account, keys: keys[index] }));
  }, [tenantId]);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [chosen, setChosen] = useState<Permission[]>(["events:ingest"]);
  const [fresh, setFresh] = useState<{ accountId: string; key: string } | null>(null);
  const [validity, setValidity] = useState("90");
  const action = useAction();
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  const own = membership.permissions.filter((p) => p !== "tenant:delete");

  const newKey = (accountId: string) =>
    action.run(async () => {
      const created = unwrap(
        await api.POST("/v1/tenants/{tenant_id}/service-accounts/{service_account_id}/keys", {
          params: { path: { tenant_id: tenantId, service_account_id: accountId } },
          body: { expires_in_days: Number(validity) },
        }),
      );
      setFresh({ accountId, key: created.key });
      reload();
    });

  return (
    <Card
      title={t.serviceAccounts}
      description={t.serviceAccountsHelp}
      actions={
        !creating && (
          <button type="button" className={button} onClick={() => setCreating(true)}>
            {t.newServiceAccount}
          </button>
        )
      }
    >
      {creating && (
        <form
          className="space-y-3 rounded-lg border bg-surface-muted/40 p-4"
          onSubmit={(event) => {
            event.preventDefault();
            action.run(async () => {
              unwrap(
                await api.POST("/v1/tenants/{tenant_id}/service-accounts", {
                  params: { path },
                  body: { name, permissions: chosen },
                }),
              );
              setName("");
              setCreating(false);
              reload();
            });
          }}
        >
          <label className="block max-w-sm space-y-1 text-sm">
            <span className="block">{t.saName}</span>
            <input className={`${input} w-full`} required placeholder="airflow-prod" value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <fieldset className="grid gap-x-6 gap-y-1.5 text-sm sm:grid-cols-2">
            <legend className="mb-2 text-xs text-muted">{t.permissions}</legend>
            {own.map((permission) => (
              <label key={permission} className="flex items-center gap-2">
                <input
                  type="checkbox"
                  className="size-4 accent-[var(--brand)]"
                  checked={chosen.includes(permission)}
                  onChange={(e) =>
                    setChosen(e.target.checked ? [...chosen, permission] : chosen.filter((k) => k !== permission))
                  }
                />
                {permissionLabel(t, permission)}
              </label>
            ))}
          </fieldset>
          <div className="flex gap-2">
            <button type="submit" className={primary} disabled={action.busy || chosen.length === 0}>
              {t.create}
            </button>
            <button type="button" className={button} onClick={() => setCreating(false)}>
              {t.cancel}
            </button>
          </div>
        </form>
      )}
      {data.length === 0 && !creating && <p className="text-sm text-muted">{t.noServiceAccounts}</p>}
      <ul className="space-y-3">
        {data.map(({ account, keys }) => {
          const disabled = account.disabled_at !== null;
          return (
            <li key={account.id} className="rounded-lg border p-4">
              <div className="flex flex-wrap items-center gap-3">
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium">
                    {account.name}
                    {disabled && <span className="font-normal text-muted"> · {t.accountDisabled}</span>}
                  </span>
                  <span className="block text-xs text-muted">
                    {account.permissions.map((p) => permissionLabel(t, p)).join(" · ")}
                  </span>
                </span>
                {!disabled && (
                  <>
                    <label className="flex items-center gap-2 text-xs text-muted">
                      {t.keyValidity}
                      <select className={`${input} text-xs`} value={validity} onChange={(e) => setValidity(e.target.value)}>
                        {["30", "90", "365"].map((days) => (
                          <option key={days} value={days}>
                            {days} {t.unitDays}
                          </option>
                        ))}
                      </select>
                    </label>
                    <button type="button" className={button} disabled={action.busy} onClick={() => newKey(account.id)}>
                      {t.newKey}
                    </button>
                    <button
                      type="button"
                      className={quietDanger}
                      disabled={action.busy}
                      onClick={() =>
                        action.run(async () => {
                          ensureOk(
                            await api.DELETE("/v1/tenants/{tenant_id}/service-accounts/{service_account_id}", {
                              params: { path: { tenant_id: tenantId, service_account_id: account.id } },
                            }),
                          );
                          reload();
                        })
                      }
                    >
                      {t.disableAccount}
                    </button>
                  </>
                )}
              </div>
              {fresh?.accountId === account.id && (
                <div className="mt-3 space-y-1 rounded-lg border border-brand/40 bg-brand-soft p-3 text-sm">
                  <p>{t.keyShownOnce}</p>
                  <CopyField value={fresh.key} />
                </div>
              )}
              {keys.length > 0 && (
                <ul className="mt-3 divide-y border-t text-sm">
                  {keys.map((key) => {
                    const revoked = key.revoked_at !== null;
                    return (
                      <li key={key.id} className="flex flex-wrap items-center gap-3 py-2">
                        <code className={`font-mono text-xs ${revoked ? "text-muted line-through" : ""}`}>{key.prefix}…</code>
                        <span className="flex-1 text-xs text-muted">
                          {revoked
                            ? t.keyRevoked
                            : [
                                t.keyExpires.replace("{date}", formatDate(locale, key.expires_at)),
                                key.last_used_at
                                  ? t.keyLastUsed.replace("{date}", formatDate(locale, key.last_used_at))
                                  : t.keyNeverUsed,
                              ].join(" · ")}
                        </span>
                        {!revoked && !disabled && (
                          <button
                            type="button"
                            className={quietDanger}
                            disabled={action.busy}
                            onClick={() =>
                              action.run(async () => {
                                ensureOk(
                                  await api.DELETE(
                                    "/v1/tenants/{tenant_id}/service-accounts/{service_account_id}/keys/{key_id}",
                                    {
                                      params: {
                                        path: { tenant_id: tenantId, service_account_id: account.id, key_id: key.id },
                                      },
                                    },
                                  ),
                                );
                                reload();
                              })
                            }
                          >
                            {t.revoke}
                          </button>
                        )}
                      </li>
                    );
                  })}
                </ul>
              )}
            </li>
          );
        })}
      </ul>
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

function CopyField({ value }: { value: string }) {
  const { t } = useApp();
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex gap-2">
      <input readOnly className={`${input} min-w-0 flex-1 font-mono text-xs`} value={value} onFocus={(e) => e.target.select()} />
      <button
        type="button"
        className={button}
        onClick={() => {
          void navigator.clipboard?.writeText(value).then(() => setCopied(true));
        }}
      >
        {copied ? t.copied : t.copy}
      </button>
    </div>
  );
}
