"use client";

import { useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { button, Card, danger, ensureOk, input, useAction } from "@/components/forms";
import { ActionError, ErrorBox } from "@/components/shell";
import { CardSkeleton, Skeleton } from "@/components/ui";
import { StateDot } from "@/components/wiring";
import { accessToken } from "@/lib/auth";
import { api, API_URL, ApiError, errorMessage, type Schemas, unwrap } from "@/lib/api/client";
import { formatDate, type Messages } from "@/lib/i18n";

type Membership = Schemas["TenantMembership"];
type AuditEvent = Schemas["AuditEvent"];

const PAGE = 50;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-/i;

// Téléchargement authentifié : le jeton ne peut pas passer par un simple lien.
async function download(path: string, filename: string) {
  const token = await accessToken();
  const response = await fetch(`${API_URL}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!response.ok) {
    const body = await response.json().catch(() => undefined);
    throw new ApiError(response.status, errorMessage(body, response.status));
  }
  const url = URL.createObjectURL(await response.blob());
  Object.assign(document.createElement("a"), { href: url, download: filename }).click();
  URL.revokeObjectURL(url);
}

function actorLabel(t: Messages, event: AuditEvent): string {
  if (event.actor_type === "system") return t.auditBySystem;
  return event.actor_type === "service_account" ? t.auditByService : t.auditByUser;
}

// Journal d'audit (F-33) : les événements du plus récent au plus ancien, filtrés par famille
// d'action, la vérification de la chaîne, les archives verrouillées et l'export.
export function AuditLog({ membership, canExport }: { membership: Membership; canExport: boolean }) {
  const { t, locale } = useApp();
  const tenantId = membership.tenant.id;
  const path = { tenant_id: tenantId };
  const [pages, setPages] = useState<AuditEvent[][]>([]);
  const [family, setFamily] = useState<string | null>(null);
  const [chain, setChain] = useState<Schemas["AuditChainStatus"] | null>(null);
  const first = useResource(
    () =>
      api
        .GET("/v1/tenants/{tenant_id}/audit-events", { params: { path, query: { newest_first: true, limit: PAGE } } })
        .then(unwrap),
    [tenantId],
  );
  const archives = useResource(
    () => api.GET("/v1/tenants/{tenant_id}/audit-events/archives", { params: { path } }).then(unwrap),
    [tenantId],
  );
  const action = useAction();
  const events = [...(first.data ?? []), ...pages.flat()];
  const families = [...new Set(events.map((e) => e.action.split(".")[0]))].sort();
  const shown = family ? events.filter((e) => e.action.startsWith(`${family}.`)) : events;
  const oldest = events.at(-1)?.seq ?? 0;
  const lastPage = pages.at(-1) ?? first.data ?? [];

  const more = () =>
    action.run(async () => {
      const page = unwrap(
        await api.GET("/v1/tenants/{tenant_id}/audit-events", {
          params: { path, query: { newest_first: true, before_seq: oldest, limit: PAGE } },
        }),
      );
      setPages([...pages, page]);
    });
  const verify = () =>
    action.run(async () => {
      setChain(unwrap(await api.GET("/v1/tenants/{tenant_id}/audit-events/verify", { params: { path } })));
    });
  const exportAs = (format: "csv" | "json") =>
    action.run(() =>
      download(`/v1/tenants/${tenantId}/audit-events/export?format=${format}`, `audit-${membership.tenant.slug}.${format}`),
    );

  let body;
  if (first.error) body = <ErrorBox message={first.error} onRetry={first.reload} />;
  else if (!first.data) body = <Skeleton className="h-40" />;
  else if (events.length === 0) body = <p className="text-sm text-muted">{t.auditEmpty}</p>;
  else
    body = (
      <>
        {families.length > 1 && (
          <div className="flex flex-wrap gap-1.5" role="group" aria-label={t.auditLog}>
            {[null, ...families].map((value) => (
              <button
                key={value ?? "all"}
                type="button"
                aria-pressed={family === value}
                onClick={() => setFamily(value)}
                className={`rounded-md border px-2 py-0.5 font-mono text-xs transition-colors ${
                  family === value ? "border-brand bg-brand-soft text-brand-ink" : "text-muted hover:text-foreground"
                }`}
              >
                {value ?? t.auditAll}
              </button>
            ))}
          </div>
        )}
        <ol className="divide-y rounded-lg border text-sm">
          {shown.map((event) => (
            <li key={event.seq} className="grid grid-cols-[3.5rem_1fr] gap-x-3 px-3 py-2 sm:grid-cols-[3.5rem_1fr_auto]">
              <span className="font-mono text-xs tabular-nums text-muted">#{event.seq}</span>
              <span className="min-w-0">
                <span className="block font-mono text-xs">{event.action}</span>
                <span className="block truncate text-xs text-muted">
                  {actorLabel(t, event)}
                  {` · ${event.object_type}`}
                  {event.object_id && ` ${UUID.test(event.object_id) ? event.object_id.slice(0, 8) : event.object_id}`}
                </span>
              </span>
              <span className="col-start-2 text-xs tabular-nums text-muted sm:col-start-auto">
                {formatDate(locale, event.created_at)}
              </span>
            </li>
          ))}
        </ol>
        {lastPage.length === PAGE && oldest > 1 && (
          <button type="button" className={button} disabled={action.busy} onClick={more}>
            {t.auditShowMore}
          </button>
        )}
      </>
    );

  return (
    <>
      <Card
        title={t.auditLog}
        description={t.auditLogHelp}
        actions={
          <div className="flex flex-wrap gap-2">
            <button type="button" className={button} disabled={action.busy} onClick={verify}>
              {t.verifyChain}
            </button>
            {canExport && (
              <>
                <button type="button" className={button} disabled={action.busy} onClick={() => exportAs("csv")}>
                  {t.exportAuditCsv}
                </button>
                <button type="button" className={button} disabled={action.busy} onClick={() => exportAs("json")}>
                  {t.exportAuditJson}
                </button>
              </>
            )}
          </div>
        }
      >
        {chain && (
          <p className="flex items-center gap-2 text-sm" role="status">
            <StateDot state={chain.intact ? "ok" : "error"} />
            {chain.intact ? t.chainIntact : t.chainBroken.replace("{n}", String(chain.first_broken_seq))}
          </p>
        )}
        {body}
        {action.error !== null && <ActionError error={action.error} />}
      </Card>
      <Card title={t.auditArchives} description={t.auditArchivesHelp}>
        {archives.error ? (
          <ErrorBox message={archives.error} onRetry={archives.reload} />
        ) : !archives.data ? (
          <CardSkeleton />
        ) : archives.data.length === 0 ? (
          <p className="text-sm text-muted">{t.noArchives}</p>
        ) : (
          <ul className="divide-y text-sm">
            {archives.data.map((batch) => (
              <li key={batch.object_key} className="flex flex-wrap items-center gap-3 py-2">
                <span className="flex-1">
                  {t.archiveRange.replace("{from}", String(batch.from_seq)).replace("{to}", String(batch.to_seq))}
                </span>
                <code className="font-mono text-xs text-muted" title={batch.sha256}>
                  {batch.sha256.slice(0, 12)}
                </code>
                <span className="text-xs text-muted">
                  {t.retainUntil.replace("{date}", formatDate(locale, batch.retain_until))}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}

// Actions sensibles, à part : l'export complet et la suppression du tenant.
export function SensitiveActions({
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

  return (
    <Card title={t.sensitiveActions} description={t.sensitiveActionsHelp}>
      <div className="divide-y rounded-lg border">
        {canExport && (
          <div className="flex flex-wrap items-center gap-3 p-4">
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-medium">{t.exportDataTitle}</span>
              <span className="block text-xs text-muted">{t.exportHelp}</span>
            </span>
            <button
              type="button"
              className={button}
              disabled={action.busy}
              onClick={() =>
                action.run(() => download(`/v1/tenants/${tenant.id}/data-export`, `autorepair-${tenant.slug}.ndjson`))
              }
            >
              {t.downloadFile}
            </button>
          </div>
        )}
        {canDelete && (
          <div className="space-y-3 p-4">
            <span className="block text-sm font-medium text-red-700 dark:text-red-400">{t.deleteTenantTitle}</span>
            {tenant.deletion_scheduled_for ? (
              <div className="flex flex-wrap items-center gap-3">
                <p className="flex-1 text-sm">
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
                <p className="text-xs text-muted">
                  {t.deleteHelp} <code className="font-mono">{tenant.slug}</code>
                </p>
                <div className="flex flex-wrap gap-2">
                  <input
                    className={`${input} font-mono`}
                    aria-label={t.deleteHelp}
                    value={confirm}
                    onChange={(e) => setConfirm(e.target.value)}
                  />
                  <button type="submit" disabled={action.busy || confirm !== tenant.slug} className={danger}>
                    {t.deleteTenant}
                  </button>
                </div>
              </form>
            )}
          </div>
        )}
      </div>
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}
