"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { AppShell, ErrorBox } from "@/components/shell";
import { ChecksTable, DiffView, Explanation, RiskBadge, Section } from "@/components/widgets";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import { formatDate, formatPercent, riskLabel } from "@/lib/i18n";

type PendingFix = Schemas["PendingFix"];
type RiskFilter = "low" | "medium" | "high";
type Exposure = { name: string; type?: string | null; owner?: string | null; url?: string | null };
type Risk = {
  level?: string;
  files?: string[];
  new_files?: string[];
  reasons?: string[];
  downstream_models?: string[];
  exposures?: Exposure[];
  sample_rows?: { before: number; after: number; quarantine?: number } | null;
};

type Channel = "web" | "email";

export function ValidationsView() {
  const params = useSearchParams();
  const linked = params.get("fix");
  // Arrivé par le lien de l'e-mail de notification : la décision est tracée comme telle.
  const channel: Channel = params.get("via") === "email" ? "email" : "web";
  return (
    <AppShell>
      {(tenantId) => <Queue tenantId={tenantId} linked={linked} channel={channel} />}
    </AppShell>
  );
}

function Queue({
  tenantId,
  linked,
  channel,
}: {
  tenantId: string;
  linked: string | null;
  channel: Channel;
}) {
  const { t, locale } = useApp();
  const [risk, setRisk] = useState<RiskFilter | "">("");
  const [selected, setSelected] = useState<string | null>(linked);
  const { data, error, reload } = useResource(
    () =>
      api
        .GET("/v1/tenants/{tenant_id}/validations/pending", {
          params: { path: { tenant_id: tenantId }, query: { risk: risk || undefined } },
        })
        .then(unwrap),
    [tenantId, risk],
  );
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <p className="text-zinc-500">{t.loading}</p>;

  const current = data.items.find((item) => item.fix_id === selected) ?? data.items[0] ?? null;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-2xl font-semibold">{t.pendingFixes}</h1>
        <span className="rounded bg-zinc-100 px-2 py-0.5 text-sm dark:bg-zinc-800">
          {data.total}
        </span>
        <select
          className="ml-auto rounded border border-zinc-300 bg-transparent px-2 py-1 text-sm dark:border-zinc-700"
          value={risk}
          onChange={(event) => setRisk(event.target.value as RiskFilter | "")}
        >
          <option value="">{t.allRisks}</option>
          {(["high", "medium", "low"] as const).map((level) => (
            <option key={level} value={level}>
              {t.risk} {riskLabel(t, level)} ({data.by_risk[level] ?? 0})
            </option>
          ))}
        </select>
      </div>
      {!data.can_decide && <p className="text-sm text-zinc-500">{t.readOnly}</p>}
      {data.items.length === 0 ? (
        <p className="text-zinc-500">{t.queueEmpty}</p>
      ) : (
        <div className="grid gap-4 lg:grid-cols-[20rem_1fr]">
          <ul className="space-y-2">
            {data.items.map((item) => (
              <li key={item.fix_id}>
                <button
                  type="button"
                  onClick={() => setSelected(item.fix_id)}
                  className={`w-full rounded border p-3 text-left text-sm ${
                    current?.fix_id === item.fix_id
                      ? "border-zinc-900 dark:border-zinc-100"
                      : "border-zinc-200 hover:border-zinc-400 dark:border-zinc-800"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium">{item.pipeline_name}</span>
                    <RiskBadge level={(item.risk as Risk | null)?.level} />
                  </div>
                  <div className="mt-1 line-clamp-2 text-zinc-600 dark:text-zinc-400">
                    {item.summary}
                  </div>
                  <div className="mt-1 text-xs text-zinc-500">
                    {formatDate(locale, item.submitted_at)} · {t.confidence}{" "}
                    {formatPercent(locale, item.confidence)}
                  </div>
                </button>
              </li>
            ))}
          </ul>
          {current && (
            <FixDetail
              key={current.fix_id}
              tenantId={tenantId}
              item={current}
              canDecide={data.can_decide}
              channel={current.fix_id === linked ? channel : "web"}
              onDecided={reload}
            />
          )}
        </div>
      )}
    </div>
  );
}

function FixDetail({
  tenantId,
  item,
  canDecide,
  channel,
  onDecided,
}: {
  tenantId: string;
  item: PendingFix;
  canDecide: boolean;
  channel: Channel;
  onDecided: () => void;
}) {
  const { t, locale } = useApp();
  const [rejecting, setRejecting] = useState(false);
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const risk = (item.risk ?? {}) as Risk;
  const path = { tenant_id: tenantId, fix_id: item.fix_id };

  async function decide(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      onDecided();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
      setBusy(false);
    }
  }

  return (
    <article className="space-y-5 rounded border border-zinc-200 p-4 dark:border-zinc-800">
      <header className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-lg font-semibold">{item.summary}</h2>
          <RiskBadge level={risk.level} />
        </div>
        <p className="text-sm text-zinc-500">
          {item.pipeline_name} · {item.category}/{item.subcategory} · {t.confidence}{" "}
          {formatPercent(locale, item.confidence)} · {t.submittedAt}{" "}
          {formatDate(locale, item.submitted_at)}
        </p>
      </header>

      <Section title={t.cause}>
        <p className="text-sm">{item.cause}</p>
        <Explanation text={item.explanation} />
        <p className="font-mono text-xs text-zinc-500">
          {t.error} : {item.error_message}
        </p>
      </Section>

      <Section title={t.fix}>
        {item.notes.length > 0 && (
          <ul className="list-disc pl-5 text-sm">
            {item.notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        )}
        <DiffView diff={item.diff} />
      </Section>

      <Section title={t.proof}>
        <ChecksTable checks={item.checks} />
      </Section>

      <Section title={t.impact}>
        <dl className="grid grid-cols-[10rem_1fr] gap-1 text-sm">
          <dt className="text-zinc-500">{t.filesChanged}</dt>
          <dd className="font-mono text-xs">{(risk.files ?? []).join(", ") || "—"}</dd>
          <dt className="text-zinc-500">{t.newFiles}</dt>
          <dd className="font-mono text-xs">{(risk.new_files ?? []).join(", ") || "—"}</dd>
          <dt className="text-zinc-500">{t.downstreamModels}</dt>
          <dd className="font-mono text-xs">{(risk.downstream_models ?? []).join(", ") || "—"}</dd>
          <dt className="text-zinc-500">{t.exposures}</dt>
          <dd className="text-xs">
            {(risk.exposures ?? []).length === 0
              ? "—"
              : (risk.exposures ?? []).map((exposure, index) => (
                  <span key={exposure.name}>
                    {index > 0 && ", "}
                    {exposure.url?.startsWith("https://") ? (
                      <a className="underline" href={exposure.url} target="_blank" rel="noreferrer">
                        {exposure.name}
                      </a>
                    ) : (
                      exposure.name
                    )}
                    {exposure.owner && ` (${exposure.owner})`}
                  </span>
                ))}
          </dd>
          {risk.sample_rows && (
            <>
              <dt className="text-zinc-500">{t.sampleRows}</dt>
              <dd className="text-xs">
                {risk.sample_rows.after}/{risk.sample_rows.before}
              </dd>
            </>
          )}
        </dl>
        {(risk.reasons ?? []).length > 0 && (
          <ul className="list-disc pl-5 text-sm text-amber-800">
            {risk.reasons?.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        )}
      </Section>

      <footer className="flex flex-wrap items-center gap-3 border-t border-zinc-100 pt-4 dark:border-zinc-800">
        {item.pr_url && (
          <a className="text-sm underline" href={item.pr_url} target="_blank" rel="noreferrer">
            {t.pullRequest}
          </a>
        )}
        <Link className="text-sm underline" href={`/incidents/${item.incident_id}`}>
          {t.incidents}
        </Link>
        {item.required_approvals > 1 && (
          <span className="text-sm text-zinc-600 dark:text-zinc-400">
            {t.approvalsCount} {(item.approvals ?? []).length}/{item.required_approvals}
            {(item.approvals ?? []).length > 0 &&
              ` · ${(item.approvals ?? []).map((a) => a.email ?? a.actor_id).join(", ")}`}
          </span>
        )}
        {canDecide && item.approval_blocked && !rejecting && (
          <span className="text-sm text-amber-800">
            {item.approval_blocked === "four_eyes" ? t.fourEyesBlocked : t.alreadyApproved}
          </span>
        )}
        {canDecide && !rejecting && (
          <div className="ml-auto flex gap-2">
            <button
              type="button"
              disabled={busy}
              className="rounded border border-red-300 px-3 py-1.5 text-sm text-red-800 disabled:opacity-50"
              onClick={() => setRejecting(true)}
            >
              {t.reject}
            </button>
            <button
              type="button"
              disabled={busy || Boolean(item.approval_blocked)}
              className="rounded bg-emerald-700 px-3 py-1.5 text-sm text-white disabled:opacity-50"
              onClick={() =>
                decide(() =>
                  api
                    .POST("/v1/tenants/{tenant_id}/fixes/{fix_id}/approve", {
                      params: { path, query: { channel } },
                    })
                    .then(unwrap),
                )
              }
            >
              {t.approve}
            </button>
          </div>
        )}
      </footer>

      {canDecide && rejecting && (
        <form
          className="space-y-2"
          onSubmit={(event) => {
            event.preventDefault();
            decide(() =>
              api
                .POST("/v1/tenants/{tenant_id}/fixes/{fix_id}/reject", {
                  params: { path, query: { channel } },
                  body: { comment },
                })
                .then(unwrap),
            );
          }}
        >
          <label className="block space-y-1 text-sm">
            <span>{t.rejectComment}</span>
            <textarea
              required
              className="w-full rounded border border-zinc-300 bg-transparent p-2 dark:border-zinc-700"
              rows={3}
              value={comment}
              onChange={(event) => setComment(event.target.value)}
            />
          </label>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              className="rounded px-3 py-1.5 text-sm"
              onClick={() => setRejecting(false)}
            >
              {t.cancel}
            </button>
            <button
              type="submit"
              disabled={busy || !comment.trim()}
              className="rounded bg-red-700 px-3 py-1.5 text-sm text-white disabled:opacity-50"
            >
              {t.confirmReject}
            </button>
          </div>
        </form>
      )}
      {error && <ErrorBox message={error} />}
    </article>
  );
}
