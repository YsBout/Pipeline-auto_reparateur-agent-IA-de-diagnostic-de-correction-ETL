"use client";

import { useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { button, Card, ensureOk, Field, input, primary, useAction } from "@/components/forms";
import { ActionError, ErrorBox } from "@/components/shell";
import { CardSkeleton } from "@/components/ui";
import { API_URL, api, unwrap } from "@/lib/api/client";
import { formatDate } from "@/lib/i18n";

// Provisionnement SCIM (F-02) : l'annuaire de l'entreprise gère les membres du tenant.
export function Scim({ tenantId }: { tenantId: string }) {
  const { t, locale } = useApp();
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useResource(
    () =>
      Promise.all([
        api.GET("/v1/tenants/{tenant_id}/scim", { params: { path } }).then(unwrap),
        api.GET("/v1/tenants/{tenant_id}/roles", { params: { path } }).then(unwrap),
      ]),
    [tenantId],
  );
  const [roleKey, setRoleKey] = useState("");
  const [token, setToken] = useState<string | null>(null);
  const action = useAction();
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  const [config, roles] = data;
  const choices = roles.filter((r) => r.key !== "owner");
  const selected = roleKey || config?.role_key || "reader";

  return (
    <Card title={t.scimTitle}>
      <p className="text-sm text-muted">{t.scimHelp}</p>
      {config && (
        <p className="text-sm">
          {t.scimActive} · {t.role} <strong>{config.role_key}</strong> · {formatDate(locale, config.created_at)}
        </p>
      )}
      {token && (
        <div role="status" className="space-y-1 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-100">
          <p>{t.scimOnce}</p>
          <p>
            {t.scimUrl} : <code>{`${API_URL}/scim/v2`}</code>
          </p>
          <p>
            {t.scimToken} : <code className="break-all">{token}</code>
          </p>
        </div>
      )}
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          action.run(async () => {
            const enabled = unwrap(
              await api.PUT("/v1/tenants/{tenant_id}/scim", { params: { path }, body: { role_key: selected } }),
            );
            setToken(enabled.token);
            reload();
          });
        }}
      >
        <Field label={t.scimRole}>
          <select className={input} value={selected} onChange={(e) => setRoleKey(e.target.value)}>
            {choices.map((role) => (
              <option key={role.key} value={role.key}>
                {role.name}
              </option>
            ))}
          </select>
        </Field>
        <button type="submit" className={primary} disabled={action.busy}>
          {config ? t.scimRenew : t.scimEnable}
        </button>
        {config && (
          <button
            type="button"
            className={button}
            disabled={action.busy}
            onClick={() =>
              action.run(async () => {
                ensureOk(await api.DELETE("/v1/tenants/{tenant_id}/scim", { params: { path } }));
                setToken(null);
                reload();
              })
            }
          >
            {t.scimDisable}
          </button>
        )}
      </form>
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}
