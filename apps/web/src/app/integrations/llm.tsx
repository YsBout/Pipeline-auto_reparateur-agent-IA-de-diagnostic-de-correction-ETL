"use client";

import { useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { button, Card, DataTable, ensureOk, Field, input, primary, td, th, thead, tr, useAction } from "@/components/forms";
import { ActionError, ErrorBox } from "@/components/shell";
import { CardSkeleton } from "@/components/ui";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import { formatDate } from "@/lib/i18n";

type Provider = Schemas["ProfileCreate"]["provider"];
type Task = "qualification" | "fix_generation" | "explanation" | "embeddings";

const PROVIDERS: Provider[] = [
  "openai", "anthropic", "gemini", "mistral", "cohere", "azure", "bedrock", "vertex_ai",
  "openrouter", "openai_compatible", "ollama", "lm_studio",
];  // prettier-ignore
// Serveurs de modèles installés chez le client : adresse par défaut et modèle d'exemple.
const LOCAL_SERVERS: Partial<Record<Provider, { url: string; model: string }>> = {
  ollama: { url: "http://localhost:11434", model: "llama3.1" },
  lm_studio: { url: "http://localhost:1234/v1", model: "qwen2.5-7b-instruct" },
};
const PROVIDER_LABELS: Partial<Record<Provider, string>> = {
  ollama: "Ollama",
  lm_studio: "LM Studio",
  openai_compatible: "openai_compatible",
};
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
  const [editing, setEditing] = useState<string | null>(null);
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  const [profiles, chains, usage] = data;
  const edited = profiles.find((p) => p.id === editing);
  const usageOf = new Map(usage.map((u) => [u.profile_id, u]));
  const enabled = profiles.filter((p) => p.enabled);
  const profileAction = (fn: () => Promise<unknown>) =>
    action.run(async () => {
      await fn();
      reload();
    });

  return (
    <Card title={t.llmProfiles}>
      <p className="text-sm text-muted">{t.llmHelp}</p>
      {profiles.length > 0 && (
        <DataTable>
          <thead className={thead}>
            <tr>
              <th className={th}>{t.tenantName}</th>
              <th className={th}>{t.model}</th>
              <th className={th}>{t.privacyLevel}</th>
              <th className={th}>{t.status}</th>
              <th className={th}>{t.monthUsage}</th>
              <th className={th} />
            </tr>
          </thead>
          <tbody>
            {profiles.map((profile) => {
              const used = usageOf.get(profile.id);
              const profilePath = { tenant_id: tenantId, profile_id: profile.id };
              return (
                <tr key={profile.id} className={tr}>
                  <td className={td}>{profile.name}</td>
                  <td className={`${td} font-mono text-xs`}>
                    {profile.provider}/{profile.model}
                  </td>
                  <td className={td}>{profile.privacy_level}</td>
                  <td className={td}>
                    {profile.enabled ? (
                      <span className="text-emerald-700 dark:text-emerald-300">
                        ✓ {t.verified}
                        {profile.verified_at ? ` (${formatDate(locale, profile.verified_at)})` : ""}
                      </span>
                    ) : (
                      <span className="text-muted">{t.notVerified}</span>
                    )}
                  </td>
                  <td className={`${td} tabular-nums`}>
                    {used ? `${used.calls} · ${used.cost.toFixed(2)} $` : "—"}
                  </td>
                  <td className={`${td} space-x-2 whitespace-nowrap text-right`}>
                    <button
                      type="button"
                      className={button}
                      disabled={action.busy}
                      aria-pressed={editing === profile.id}
                      onClick={() => setEditing(editing === profile.id ? null : profile.id)}
                    >
                      {t.edit}
                    </button>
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
        </DataTable>
      )}
      {enabled.length > 0 && (
        <div className="space-y-2">
          <h3 className="text-sm font-semibold">{t.routing}</h3>
          <p className="text-xs text-muted">{t.routingHelp}</p>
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
      {edited ? (
        <ProfileForm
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
        <ProfileForm tenantId={tenantId} onDone={reload} />
      )}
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
    <div className="space-y-1 rounded-lg border p-3 text-sm">
      <div className="font-medium">{label}</div>
      <div className="flex flex-wrap items-center gap-2">
        <select className={input} value={first} onChange={(e) => setFirst(e.target.value)}>
          <option value="">{t.deterministicOnly}</option>
          {options()}
        </select>
        <span className="text-muted">{t.thenFallback}</span>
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

// Création, ou modification d'un profil : la clé n'est jamais réaffichée (laissée vide, elle
// est gardée). Changer de fournisseur, de modèle, d'adresse ou de clé impose une nouvelle
// vérification avant que le profil resserve.
function ProfileForm({
  tenantId,
  editing,
  onDone,
  onCancel,
}: {
  tenantId: string;
  editing?: Schemas["Profile"];
  onDone: () => void;
  onCancel?: () => void;
}) {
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
  const [form, setForm] = useState(
    editing
      ? {
          ...empty,
          name: editing.name,
          provider: editing.provider,
          model: editing.model,
          base_url: editing.base_url ?? "",
          privacy_level: editing.privacy_level ?? "masked",
          retention: editing.retention ?? "30d",
          monthly_cost_budget: editing.monthly_cost_budget == null ? "" : String(editing.monthly_cost_budget),
        }
      : empty,
  );
  const action = useAction();
  const set = (key: keyof typeof empty, value: string) => setForm({ ...form, [key]: value });
  const local = LOCAL_SERVERS[form.provider];
  // Un serveur local reçoit son adresse par défaut, sauf si une autre a été saisie.
  const chooseProvider = (provider: Provider) => {
    const defaults = Object.values(LOCAL_SERVERS).map((server) => server.url);
    const baseUrl =
      !form.base_url || defaults.includes(form.base_url)
        ? (LOCAL_SERVERS[provider]?.url ?? "")
        : form.base_url;
    setForm({ ...form, provider, base_url: baseUrl });
  };
  return (
    <form
      className="space-y-3 rounded-lg border border-dashed bg-surface-muted/30 p-4"
      onSubmit={(event) => {
        event.preventDefault();
        action.run(async () => {
          const body = {
            // Valeurs par défaut de l'API à la création ; celles du profil à la modification.
            temperature: editing?.temperature ?? 0,
            max_tokens: editing?.max_tokens ?? 4000,
            timeout_seconds: editing?.timeout_seconds ?? 60,
            max_retries: editing?.max_retries ?? 2,
            monthly_token_budget: editing?.monthly_token_budget ?? null,
            requests_per_minute: editing?.requests_per_minute ?? null,
            name: form.name,
            provider: form.provider,
            model: form.model,
            base_url: form.base_url || null,
            api_key: form.api_key || null,
            privacy_level: form.privacy_level,
            retention: form.retention,
            monthly_cost_budget: form.monthly_cost_budget ? Number(form.monthly_cost_budget) : null,
          };
          if (editing) {
            unwrap(
              await api.PATCH("/v1/tenants/{tenant_id}/llm/profiles/{profile_id}", {
                params: { path: { tenant_id: tenantId, profile_id: editing.id } },
                body,
              }),
            );
          } else {
            unwrap(
              await api.POST("/v1/tenants/{tenant_id}/llm/profiles", {
                params: { path: { tenant_id: tenantId } },
                body,
              }),
            );
            setForm(empty);
          }
          onDone();
        });
      }}
    >
      <h3 className="text-sm font-semibold">
        {editing ? t.editProfile.replace("{name}", editing.name) : t.newProfile}
      </h3>
      <div className="grid gap-3 md:grid-cols-3">
        <Field label={t.tenantName}>
          <input className={`${input} w-full`} required value={form.name} onChange={(e) => set("name", e.target.value)} />
        </Field>
        <Field label={t.provider}>
          <select
            className={`${input} w-full`}
            value={form.provider}
            onChange={(e) => chooseProvider(e.target.value as Provider)}
          >
            {PROVIDERS.map((p) => (
              <option key={p} value={p}>
                {LOCAL_SERVERS[p] ? `${PROVIDER_LABELS[p]} (${t.localServer})` : (PROVIDER_LABELS[p] ?? p)}
              </option>
            ))}
          </select>
        </Field>
        <Field label={t.model}>
          <input
            className={`${input} w-full`}
            required
            placeholder={local?.model}
            value={form.model}
            onChange={(e) => set("model", e.target.value)}
          />
        </Field>
        <Field label={t.baseUrl}>
          <input
            className={`${input} w-full`}
            placeholder={local?.url}
            value={form.base_url}
            onChange={(e) => set("base_url", e.target.value)}
          />
        </Field>
        <Field label={local ? t.apiKeyOptional : t.apiKey}>
          <input
            className={`${input} w-full`}
            type="password"
            autoComplete="off"
            placeholder={editing?.has_secret ? t.keepSecret : undefined}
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
      {local && (
        <div className="rounded-lg border border-sky-200 bg-sky-50 p-3 text-sm text-sky-900 dark:border-sky-900 dark:bg-sky-950 dark:text-sky-100">
          {form.provider === "ollama" ? t.ollamaHelp : t.lmStudioHelp}
        </div>
      )}
      <p className="text-xs text-muted">{editing ? t.editProfileHelp : t.secretHelp}</p>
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
