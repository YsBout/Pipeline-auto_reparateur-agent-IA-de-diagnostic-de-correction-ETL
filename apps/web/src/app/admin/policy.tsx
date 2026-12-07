"use client";

import { useState, type ReactNode } from "react";

import { useApp, useResource } from "@/components/app-context";
import { button, Card, input, primary, useAction } from "@/components/forms";
import { ActionError, ErrorBox } from "@/components/shell";
import { CardSkeleton } from "@/components/ui";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import { formatPercent } from "@/lib/i18n";

type Policy = Schemas["Policy"];
type Scope = "agent" | "policy";

// Largeur commune des réponses : nombres, listes et cases s'alignent sur le même bord.
const CONTROL = "w-44 shrink-0";

// La politique du tenant, rangée par question. L'onglet Agent en montre le fonctionnement et
// les limites ; l'onglet Politique, la validation, les données et l'accès. Chacun enregistre
// la politique entière : ce que l'autre onglet règle n'est pas touché.
export function PolicyEditor({ tenantId, scope }: { tenantId: string; scope: Scope }) {
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useResource(
    () => api.GET("/v1/tenants/{tenant_id}/policy", { params: { path } }).then(unwrap),
    [tenantId],
  );
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  return <Editor key={JSON.stringify(data)} tenantId={tenantId} scope={scope} saved={data} onSaved={reload} />;
}

function Editor({ tenantId, scope, saved, onSaved }: { tenantId: string; scope: Scope; saved: Policy; onSaved: () => void }) {
  const { t, locale } = useApp();
  const [draft, setDraft] = useState<Policy>(saved);
  const action = useAction();
  const set = <K extends keyof Policy>(key: K, value: Policy[K]) => setDraft({ ...draft, [key]: value });
  const changed = (Object.keys(draft) as (keyof Policy)[]).filter(
    (key) => JSON.stringify(draft[key] ?? null) !== JSON.stringify(saved[key] ?? null),
  ).length;
  const save = () =>
    action.run(async () => {
      unwrap(await api.PUT("/v1/tenants/{tenant_id}/policy", { params: { path: { tenant_id: tenantId } }, body: draft }));
      onSaved();
    });

  const sections: ReactNode =
    scope === "agent" ? (
      <>
        <Card title={t.howAgentWorks}>
          <div className="grid gap-3 md:grid-cols-2" role="radiogroup" aria-label={t.agentEngine}>
            {(
              [
                ["state_graph", t.agentEngineStateGraph, t.engineStateGraphHelp],
                ["llm", t.agentEngineLlm, t.engineLlmHelp],
              ] as const
            ).map(([value, label, help]) => {
              const active = (draft.agent_engine ?? "state_graph") === value;
              return (
                <button
                  key={value}
                  type="button"
                  role="radio"
                  aria-checked={active}
                  onClick={() => set("agent_engine", value)}
                  className={`rounded-lg border p-4 text-left transition-colors ${
                    active ? "border-brand ring-1 ring-inset ring-brand" : "hover:border-zinc-400 dark:hover:border-zinc-500"
                  }`}
                >
                  <span className="flex items-center gap-2 text-sm font-medium">
                    <span
                      className={`grid size-4 place-items-center rounded-full border ${active ? "border-brand" : ""}`}
                      aria-hidden="true"
                    >
                      {active && <span className="size-2 rounded-full bg-brand" />}
                    </span>
                    {label}
                  </span>
                  <span className="mt-1 block pl-6 text-xs text-muted">{help}</span>
                </button>
              );
            })}
          </div>
        </Card>
        <Card title={t.agentLimits} description={t.agentLimitsHelp}>
          <Rows>
            <Row label={t.pTokenBudget}>
              <Amount
                value={draft.incident_token_budget}
                unit={t.unitTokens}
                min={1000}
                max={10_000_000}
                optional
                onChange={(v) => set("incident_token_budget", v)}
              />
            </Row>
            <Row label={t.pMaxMinutes}>
              <Amount value={draft.incident_max_minutes} unit={t.unitMinutes} min={1} max={1440} onChange={(v) => set("incident_max_minutes", v ?? 30)} />
            </Row>
            <Row label={t.pReuse} help={t.pReuseHelp}>
              <select
                className={`${input} ${CONTROL}`}
                value={draft.reuse_min_similarity == null ? "" : String(draft.reuse_min_similarity)}
                onChange={(e) => set("reuse_min_similarity", e.target.value === "" ? null : Number(e.target.value))}
              >
                {["1", "0.95", "0.9", "0.85", "0.8"].map((value) => (
                  <option key={value} value={value}>
                    {formatPercent(locale, Number(value))}
                  </option>
                ))}
                <option value="">{t.reuseNever}</option>
              </select>
            </Row>
          </Rows>
        </Card>
        <Card title={t.specialistsTitle} description={t.specialistsHelp}>
          <Rows>
            {(
              [
                ["reviewer", t.specialistReviewer, t.specialistReviewerHelp],
                ["category_fixers", t.specialistCategoryFixers, t.specialistCategoryFixersHelp],
                ["data_analyst", t.specialistDataAnalyst, t.specialistDataAnalystHelp],
              ] as const
            ).map(([key, label, help]) => (
              <Toggle
                key={key}
                label={label}
                help={help}
                checked={(draft.specialist_agents ?? []).includes(key)}
                onChange={(on) =>
                  set(
                    "specialist_agents",
                    on
                      ? [...new Set([...(draft.specialist_agents ?? []), key])]
                      : (draft.specialist_agents ?? []).filter((k) => k !== key),
                  )
                }
              />
            ))}
          </Rows>
        </Card>
      </>
    ) : (
      <>
        <Card title={t.secSubmission}>
          <Rows>
            <Row label={t.pMinConfidence} help={t.pMinConfidenceHelp}>
              <Amount
                value={draft.min_fix_confidence == null ? null : Math.round(draft.min_fix_confidence * 100)}
                unit="%"
                min={0}
                max={100}
                onChange={(v) => set("min_fix_confidence", (v ?? 0) / 100)}
              />
            </Row>
            <Row label={t.pMaxFiles}>
              <Amount value={draft.max_changed_files} unit={t.unitFiles} min={1} max={100} onChange={(v) => set("max_changed_files", v ?? 10)} />
            </Row>
            <Row label={t.pDual}>
              <select
                className={`${input} ${CONTROL}`}
                value={draft.dual_approval_risk ?? ""}
                onChange={(e) => set("dual_approval_risk", (e.target.value || null) as Policy["dual_approval_risk"])}
              >
                <option value="high">{t.dualApprovalHigh}</option>
                <option value="medium">{t.dualApprovalMedium}</option>
                <option value="low">{t.dualApprovalLow}</option>
                <option value="">{t.dualApprovalNever}</option>
              </select>
            </Row>
            <Row label={t.pReminder}>
              <Amount
                value={draft.validation_reminder_hours}
                unit={t.unitHours}
                min={1}
                max={168}
                optional
                onChange={(v) => set("validation_reminder_hours", v)}
              />
            </Row>
            <Toggle label={t.pFourEyes} help={t.pFourEyesHelp} checked={Boolean(draft.four_eyes)} onChange={(v) => set("four_eyes", v)} />
          </Rows>
        </Card>
        <Card title={t.secData}>
          <Rows>
            <Row label={t.pSensitive} help={t.pSensitiveHelp}>
              <Chips values={draft.sensitive_columns ?? []} onChange={(v) => set("sensitive_columns", v)} />
            </Row>
            <Toggle label={t.pKeepSamples} checked={Boolean(draft.keep_samples)} onChange={(v) => set("keep_samples", v)} />
            <Row label={t.pRunsRet} help={t.maxShort.replace("{n}", "90")}>
              <Amount value={draft.runs_retention_days} unit={t.unitDays} min={1} max={90} onChange={(v) => set("runs_retention_days", v ?? 90)} />
            </Row>
            <Row label={t.pSamplesRet} help={t.maxShort.replace("{n}", "30")}>
              <Amount value={draft.samples_retention_days} unit={t.unitDays} min={1} max={30} onChange={(v) => set("samples_retention_days", v ?? 30)} />
            </Row>
            <Row label={t.pIncidentsRet} help={t.maxShort.replace("{n}", "730")}>
              <Amount value={draft.incidents_retention_days} unit={t.unitDays} min={30} max={730} onChange={(v) => set("incidents_retention_days", v ?? 730)} />
            </Row>
          </Rows>
        </Card>
        <Card title={t.secAccess}>
          <Rows>
            <Toggle label={t.pMfa} checked={Boolean(draft.require_mfa)} onChange={(v) => set("require_mfa", v)} />
            <Toggle label={t.pSso} checked={Boolean(draft.require_sso)} onChange={(v) => set("require_sso", v)} />
          </Rows>
        </Card>
      </>
    );

  return (
    <div className="space-y-6">
      {sections}
      {(changed > 0 || action.error !== null || action.done) && (
        <div className="sticky bottom-4 z-20 flex flex-wrap items-center gap-3 rounded-xl border bg-surface px-4 py-3 shadow-sm">
          <span className="flex-1 text-sm">
            {changed > 0 ? t.unsavedChanges.replace("{n}", String(changed)) : action.done ? t.saved : ""}
          </span>
          {changed > 0 && (
            <>
              <button type="button" className={button} disabled={action.busy} onClick={() => setDraft(saved)}>
                {t.discardChanges}
              </button>
              <button type="button" className={primary} disabled={action.busy} onClick={save}>
                {t.save}
              </button>
            </>
          )}
          {action.error !== null && <ActionError error={action.error} />}
        </div>
      )}
    </div>
  );
}

function Rows({ children }: { children: ReactNode }) {
  return <div className="divide-y">{children}</div>;
}

// Une ligne de réglage : la question à gauche, la réponse à droite.
function Row({ label, help, children }: { label: string; help?: string; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 py-3 first:pt-0 last:pb-0">
      <div className="min-w-0 space-y-0.5">
        <p className="text-sm">{label}</p>
        {help && <p className="text-xs text-muted">{help}</p>}
      </div>
      {children}
    </div>
  );
}

function Toggle({ label, help, checked, onChange }: { label: string; help?: string; checked: boolean; onChange: (value: boolean) => void }) {
  return (
    <label className="flex cursor-pointer items-center justify-between gap-3 py-3 first:pt-0 last:pb-0">
      <span className="min-w-0 space-y-0.5">
        <span className="block text-sm">{label}</span>
        {help && <span className="block text-xs text-muted">{help}</span>}
      </span>
      <span className={`${CONTROL} flex`}>
        <input type="checkbox" className="size-4 accent-[var(--brand)]" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      </span>
    </label>
  );
}

// Nombre avec son unité à côté ; vide = sans limite quand le réglage le permet.
function Amount({
  value,
  unit,
  min,
  max,
  optional = false,
  onChange,
}: {
  value: number | null | undefined;
  unit: string;
  min: number;
  max: number;
  optional?: boolean;
  onChange: (value: number | null) => void;
}) {
  const { t } = useApp();
  return (
    <span className={`${CONTROL} flex items-center rounded-lg border bg-surface shadow-sm focus-within:border-brand focus-within:ring-2 focus-within:ring-brand/20`}>
      <input
        className="min-w-0 flex-1 bg-transparent py-1.5 pl-2.5 text-right text-sm tabular-nums outline-none placeholder:text-muted"
        type="number"
        min={min}
        max={max}
        placeholder={optional ? t.noLimit : undefined}
        value={value ?? ""}
        onChange={(e) => onChange(e.target.value === "" ? (optional ? null : min) : Number(e.target.value))}
      />
      <span className="w-16 shrink-0 pl-2 text-sm text-muted">{unit}</span>
    </span>
  );
}

// Colonnes sensibles en étiquettes : Entrée ou virgule ajoute, la croix retire.
function Chips({ values, onChange }: { values: string[]; onChange: (values: string[]) => void }) {
  const { t } = useApp();
  const [text, setText] = useState("");
  const add = () => {
    const names = text.split(/[\s,;]+/).map((v) => v.trim()).filter(Boolean);
    if (names.length) onChange([...new Set([...values, ...names])]);
    setText("");
  };
  return (
    <div className="flex w-full max-w-md flex-wrap items-center gap-1.5 rounded-lg border bg-surface px-2 py-1.5">
      {values.map((name) => (
        <span key={name} className="inline-flex items-center gap-1 rounded-md bg-surface-muted px-2 py-0.5 font-mono text-xs">
          {name}
          <button
            type="button"
            className="text-muted hover:text-foreground"
            aria-label={t.removeItem.replace("{name}", name)}
            onClick={() => onChange(values.filter((v) => v !== name))}
          >
            ×
          </button>
        </span>
      ))}
      <input
        className="min-w-24 flex-1 bg-transparent px-1 py-0.5 font-mono text-xs outline-none"
        value={text}
        placeholder="email, iban"
        onChange={(e) => setText(e.target.value)}
        onBlur={add}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === ",") {
            e.preventDefault();
            add();
          }
        }}
      />
    </div>
  );
}
