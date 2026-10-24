"use client";

import { useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { button, Card, ensureOk, Field, input, primary, useAction } from "@/components/forms";
import { ActionError, ErrorBox } from "@/components/shell";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import { formatDate } from "@/lib/i18n";

type Provider = Schemas["ProfileCreate"]["provider"];
type Task = "qualification" | "fix_generation" | "explanation" | "embeddings";

const PROVIDERS: Provider[] = [
  "openai", "anthropic", "gemini", "mistral", "cohere", "azure", "bedrock", "vertex_ai",
  "openrouter", "openai_compatible",
];  // prettier-ignore
const TASKS: Task[] = ["qualification", "fix_generation", "explanation", "embeddings"];

// Profils LLM du client (chapitre 5) : clé au coffre, vérification avant activation,
// chaîne de repli par tâche, consommation du mois.
export function LlmProfiles({ tenantId }: { tenantId: string }) {
  const { t, locale } = useApp();
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useResource(
    () =>
      Promise.all([
        api.GET("/v1/tenants/{tenant_id}/llm/profiles", { params: { path } }).then(unwrap),
        api.GET("/v1/tenants/{tenant_id}/llm/assignments", { params: { path } }).then(unwrap),
        api.GET("/v1/tenants/{tenant_id}/llm/usage", { params: { path } }).then(unwrap),
      ]),
    [tenantId],
  );
  const action = useAction();
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <p className="text-zinc-500">{t.loading}</p>;
  const [profiles, chains, usage] = data;
  const usageOf = new Map(usage.map((u) => [u.profile_id, u]));
  const enabled = profiles.filter((p) => p.enabled);
  const profileAction = (fn: () => Promise<unknown>) =>
    action.run(async () => {
      await fn();
      reload();
    });

  return (
    <Card title={t.llmProfiles}>
      <p className="text-sm text-zinc-600 dark:text-zinc-400">{t.llmHelp}</p>
      {profiles.length > 0 && (
        <table className="w-full text-left text-sm">
          <thead className="text-xs text-zinc-500">
            <tr>
              <th className="py-1 pr-3">{t.tenantName}</th>
              <th className="py-1 pr-3">{t.model}</th>
              <th className="py-1 pr-3">{t.privacyLevel}</th>
              <th className="py-1 pr-3">{t.status}</th>
              <th className="py-1 pr-3">{t.monthUsage}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {profiles.map((profile) => {
              const used = usageOf.get(profile.id);
              const profilePath = { tenant_id: tenantId, profile_id: profile.id };
              return (
                <tr key={profile.id} className="border-t border-zinc-100 dark:border-zinc-800">
                  <td className="py-2 pr-3">{profile.name}</td>
                  <td className="py-2 pr-3 font-mono text-xs">
                    {profile.provider}/{profile.model}
                  </td>
                  <td className="py-2 pr-3">{profile.privacy_level}</td>
                  <td className="py-2 pr-3">
                    {profile.enabled ? (
                      <span className="text-emerald-700">
                        ✓ {t.verified}
                        {profile.verified_at ? ` (${formatDate(locale, profile.verified_at)})` : ""}
                      </span>
                    ) : (
                      <span className="text-zinc-500">{t.notVerified}</span>
                    )}
                  </td>
                  <td className="py-2 pr-3 tabular-nums">
                    {used ? `${used.calls} · ${used.cost.toFixed(2)} $` : "—"}
                  </td>
                  <td className="space-x-2 py-2 text-right whitespace-nowrap">
                    <button
                      type="button"
                      className={button}
                      disabled={action.busy}
                      onClick={() =>
                        profileAction(async () =>
                          unwrap(
                            await api.POST("/v1/tenants/{tenant_id}/llm/profiles/{profile_id}/verify", {
                              params: { path: profilePath },
                            }),
                          ),
                        )
                      }
                    >
                      {t.verify}
                    </button>
                    <button
                      type="button"
                      className={button}
                      disabled={action.busy}
                      onClick={() =>
                        profileAction(async () =>
                          ensureOk(
                            await api.DELETE("/v1/tenants/{tenant_id}/llm/profiles/{profile_id}", {
                              params: { path: profilePath },
                            }),
                          ),
                        )
                      }
                    >
                      {t.remove}
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {enabled.length > 0 && (
        <div className="space-y-2">
          <h3 className="text-sm font-semibold">{t.routing}</h3>
          <p className="text-xs text-zinc-500">{t.routingHelp}</p>
          <div className="grid gap-2 md:grid-cols-2">
            {TASKS.map((task) => (
              <Routing
                key={`${task}:${(chains[task] ?? []).join(",")}`}
                task={task}
                profiles={enabled}
                chain={chains[task] ?? []}
                busy={action.busy}
                onSave={(chain) =>
                  profileAction(async () =>
                    ensureOk(
                      await api.PUT("/v1/tenants/{tenant_id}/llm/assignments/{task}", {
                        params: { path: { tenant_id: tenantId, task } },
                        body: { profile_ids: chain },
                      }),
                    ),
                  )
                }
              />
            ))}
          </div>
        </div>
      )}
      <NewProfile tenantId={tenantId} onCreated={reload} />
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

function Routing({
  task,
  profiles,
  chain,
  busy,
  onSave,
}: {
  task: Task;
  profiles: Schemas["Profile"][];
  chain: string[];
  busy: boolean;
  onSave: (chain: string[]) => void;
}) {
  const { t } = useApp();
  // Premier profil, puis un repli : la chaîne de l'API en accepte jusqu'à cinq.
  const [first, setFirst] = useState(chain[0] ?? "");
  const [fallback, setFallback] = useState(chain[1] ?? "");
  const label = {
    qualification: t.taskQualification,
    fix_generation: t.taskFix,
    explanation: t.taskExplanation,
    embeddings: t.taskEmbeddings,
  }[task];
  const options = (exclude?: string) =>
    profiles
      .filter((p) => p.id !== exclude)
      .map((p) => (
        <option key={p.id} value={p.id}>
          {p.name}
        </option>
      ));
  return (
    <div className="space-y-1 rounded border border-zinc-100 p-2 text-sm dark:border-zinc-800">
      <div className="font-medium">{label}</div>
      <div className="flex flex-wrap items-center gap-2">
        <select className={input} value={first} onChange={(e) => setFirst(e.target.value)}>
          <option value="">{t.deterministicOnly}</option>
          {options()}
        </select>
        <span className="text-zinc-500">{t.thenFallback}</span>
        <select
          className={input}
          value={fallback}
          disabled={!first}
          onChange={(e) => setFallback(e.target.value)}
        >
          <option value="">{t.none}</option>
          {options(first)}
        </select>
        <button
          type="button"
          className={button}
          disabled={busy}
          onClick={() => onSave([first, fallback].filter(Boolean))}
        >
          {t.save}
        </button>
      </div>
    </div>
  );
}

function NewProfile({ tenantId, onCreated }: { tenantId: string; onCreated: () => void }) {
  const { t } = useApp();
  const empty = {
    name: "",
    provider: "openai" as Provider,
    model: "",
    base_url: "",
    api_key: "",
    privacy_level: "masked" as Schemas["ProfileCreate"]["privacy_level"],
    retention: "30d" as Schemas["ProfileCreate"]["retention"],
    monthly_cost_budget: "",
  };
  const [form, setForm] = useState(empty);
  const action = useAction();
  const set = (key: keyof typeof empty, value: string) => setForm({ ...form, [key]: value });
  return (
    <form
      className="space-y-3 border-t border-zinc-100 pt-4 dark:border-zinc-800"
      onSubmit={(event) => {
        event.preventDefault();
        action.run(async () => {
          unwrap(
            await api.POST("/v1/tenants/{tenant_id}/llm/profiles", {
              params: { path: { tenant_id: tenantId } },
              body: {
                // Valeurs par défaut de l'API, réglables plus tard.
                temperature: 0,
                max_tokens: 4000,
                timeout_seconds: 60,
                max_retries: 2,
                name: form.name,
                provider: form.provider,
                model: form.model,
                base_url: form.base_url || null,
                api_key: form.api_key || null,
                privacy_level: form.privacy_level,
                retention: form.retention,
                monthly_cost_budget: form.monthly_cost_budget
                  ? Number(form.monthly_cost_budget)
                  : null,
              },
            }),
          );
          setForm(empty);
          onCreated();
        });
      }}
    >
      <h3 className="text-sm font-semibold">{t.newProfile}</h3>
      <div className="grid gap-3 md:grid-cols-3">
        <Field label={t.tenantName}>
          <input className={`${input} w-full`} required value={form.name} onChange={(e) => set("name", e.target.value)} />
        </Field>
        <Field label={t.provider}>
          <select className={`${input} w-full`} value={form.provider} onChange={(e) => set("provider", e.target.value)}>
            {PROVIDERS.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
        </Field>
        <Field label={t.model}>
          <input className={`${input} w-full`} required value={form.model} onChange={(e) => set("model", e.target.value)} />
        </Field>
        <Field label={t.baseUrl}>
          <input className={`${input} w-full`} value={form.base_url} onChange={(e) => set("base_url", e.target.value)} />
        </Field>
        <Field label={t.apiKey}>
          <input
            className={`${input} w-full`}
            type="password"
            autoComplete="off"
            value={form.api_key}
            onChange={(e) => set("api_key", e.target.value)}
          />
        </Field>
        <Field label={t.monthlyBudget}>
          <input
            className={`${input} w-full`}
            type="number"
            min={0}
            step="0.01"
            value={form.monthly_cost_budget}
            onChange={(e) => set("monthly_cost_budget", e.target.value)}
          />
        </Field>
        <Field label={t.privacyLevel}>
          <select className={`${input} w-full`} value={form.privacy_level} onChange={(e) => set("privacy_level", e.target.value)}>
            <option value="metadata">{t.privacyMetadata}</option>
            <option value="masked">{t.privacyMasked}</option>
            <option value="raw">{t.privacyRaw}</option>
          </select>
        </Field>
        <Field label={t.retention}>
          <select className={`${input} w-full`} value={form.retention} onChange={(e) => set("retention", e.target.value)}>
            <option value="30d">{t.retention30d}</option>
            <option value="zero">{t.retentionZero}</option>
          </select>
        </Field>
      </div>
      <p className="text-xs text-zinc-500">{t.secretHelp}</p>
      <button type="submit" className={primary} disabled={action.busy}>
        {t.create}
      </button>
      {action.error !== null && <ActionError error={action.error} />}
    </form>
  );
}
