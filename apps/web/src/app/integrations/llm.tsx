"use client";

import { useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { button, Card, ensureOk, Field, input, primary, quietDanger, useAction } from "@/components/forms";
import { ActionError, ErrorBox } from "@/components/shell";
import { CardSkeleton } from "@/components/ui";
import { StateDot } from "@/components/wiring";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import { formatDate } from "@/lib/i18n";

type Provider = Schemas["ProfileCreate"]["provider"];
type Task = "qualification" | "data_analysis" | "fix_generation" | "review" | "explanation" | "embeddings";

const PROVIDERS: Provider[] = [
  "openai", "anthropic", "gemini", "mistral", "cohere", "azure", "bedrock", "vertex_ai",
  "openrouter", "openai_compatible", "ollama", "lm_studio",
];  // prettier-ignore
// Serveurs de modèles installés chez le client : adresse par défaut et modèle d'exemple.
const LOCAL_SERVERS: Partial<Record<Provider, { url: string; model: string }>> = {
  ollama: { url: "http://localhost:11434", model: "llama3.1" },
  lm_studio: { url: "http://localhost:1234/v1", model: "qwen2.5-7b-instruct" },
};
// Noms des fournisseurs tels qu'on les connaît, pas leur identifiant technique.
export const PROVIDER_LABELS: Record<Provider, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  gemini: "Google Gemini",
  mistral: "Mistral",
  cohere: "Cohere",
  azure: "Azure OpenAI",
  bedrock: "AWS Bedrock",
  vertex_ai: "Vertex AI",
  openrouter: "OpenRouter",
  openai_compatible: "Compatible OpenAI",
  ollama: "Ollama",
  lm_studio: "LM Studio",
};
const TASKS: Task[] = ["qualification", "data_analysis", "fix_generation", "review", "explanation", "embeddings"];

// Profils LLM du client (chapitre 5) : clé au coffre, vérification avant activation,
// chaîne de repli par tâche, consommation du mois. En tête, qui répond à chaque tâche : une
// tâche sans modèle actif explique à elle seule un agent qui « ne propose rien ».
export function LlmProfiles({ tenantId }: { tenantId: string }) {
  const { t } = useApp();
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
  const [adding, setAdding] = useState(false);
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
    <div className="space-y-6">
      <Card title={t.routingTitle} description={t.routingIntro}>
        <ul className="divide-y rounded-lg border">
          {TASKS.map((task) => (
            <Routing
              key={`${task}:${(chains[task] ?? []).join(",")}`}
              task={task}
              profiles={enabled}
              all={profiles}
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
        </ul>
        {enabled.length === 0 && <p className="text-sm text-muted">{t.verifyFirst}</p>}
      </Card>

      <Card
        title={t.profilesTitle}
        description={t.llmHelp}
        actions={
          !adding && !edited ? (
            <button type="button" className={button} onClick={() => setAdding(true)}>
              {t.addProfile}
            </button>
          ) : undefined
        }
      >
        {profiles.length > 0 && (
          <ul className="divide-y rounded-lg border">
            {profiles.map((profile) => (
              <ProfileRow
                key={profile.id}
                profile={profile}
                usage={usageOf.get(profile.id)}
                busy={action.busy}
                editing={editing === profile.id}
                onEdit={() => {
                  setAdding(false);
                  setEditing(editing === profile.id ? null : profile.id);
                }}
                onVerify={() =>
                  profileAction(async () =>
                    unwrap(
                      await api.POST("/v1/tenants/{tenant_id}/llm/profiles/{profile_id}/verify", {
                        params: { path: { tenant_id: tenantId, profile_id: profile.id } },
                      }),
                    ),
                  )
                }
                onRemove={() =>
                  profileAction(async () =>
                    ensureOk(
                      await api.DELETE("/v1/tenants/{tenant_id}/llm/profiles/{profile_id}", {
                        params: { path: { tenant_id: tenantId, profile_id: profile.id } },
                      }),
                    ),
                  )
                }
              />
            ))}
          </ul>
        )}
        {edited && (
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
        )}
        {(adding || profiles.length === 0) && !edited && (
          <ProfileForm
            tenantId={tenantId}
            onDone={() => {
              setAdding(false);
              reload();
            }}
            onCancel={profiles.length > 0 ? () => setAdding(false) : undefined}
          />
        )}
        {action.error !== null && <ActionError error={action.error} />}
      </Card>
    </div>
  );
}

const PRIVACY_LABELS = { metadata: "privacyMetadata", masked: "privacyMasked", raw: "privacyRaw" } as const;

function ProfileRow({
  profile,
  usage,
  busy,
  editing,
  onEdit,
  onVerify,
  onRemove,
}: {
  profile: Schemas["Profile"];
  usage: Schemas["Usage"] | undefined;
  busy: boolean;
  editing: boolean;
  onEdit: () => void;
  onVerify: () => void;
  onRemove: () => void;
}) {
  const { t, locale } = useApp();
  const money = new Intl.NumberFormat(locale === "fr" ? "fr-FR" : "en-GB", { style: "currency", currency: "USD" });
  const latency = (profile.verification as { latency_ms?: number } | null)?.latency_ms;
  const budget = profile.monthly_cost_budget;
  const share = budget ? Math.min(1, (usage?.cost ?? 0) / budget) : null;
  return (
    <li className="flex flex-wrap items-center gap-x-6 gap-y-3 px-4 py-3">
      <div className="min-w-48 flex-1 space-y-1">
        <p className="font-medium">{profile.name}</p>
        <p className="text-xs text-muted">
          {PROVIDER_LABELS[profile.provider]} · <span className="font-mono">{profile.model}</span>
          {" · "}
          {t[PRIVACY_LABELS[profile.privacy_level ?? "masked"]]}
        </p>
      </div>
      <p className="flex w-64 items-center gap-2 text-xs text-muted">
        <StateDot state={profile.enabled ? "ok" : "unknown"} />
        {profile.enabled && profile.verified_at
          ? `${t.verifiedOn.replace("{date}", formatDate(locale, profile.verified_at))}${latency ? ` · ${latency} ms` : ""}`
          : t.verifyNeeded}
      </p>
      <div className="w-44 space-y-1 text-xs text-muted">
        <p className="tabular-nums">
          {t.callsThisMonth.replace("{n}", String(usage?.calls ?? 0))} · {money.format(usage?.cost ?? 0)}
          {budget ? ` ${t.budgetOf.replace("{budget}", money.format(budget))}` : ""}
        </p>
        {share !== null && (
          <span className="block h-1 rounded-full bg-surface-muted" aria-hidden="true">
            <span
              className={`block h-full rounded-full ${share >= 0.8 ? "bg-amber-500" : "bg-brand"}`}
              style={{ width: `${share * 100}%` }}
            />
          </span>
        )}
      </div>
      <div className="flex items-center gap-2">
        <button type="button" className={button} disabled={busy} onClick={onVerify}>
          {t.verify}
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

// Une tâche : ce qu'elle fait, le modèle qui répond, puis celui qui prend le relais.
function Routing({
  task,
  profiles,
  all,
  chain,
  busy,
  onSave,
}: {
  task: Task;
  profiles: Schemas["Profile"][];
  all: Schemas["Profile"][];
  chain: string[];
  busy: boolean;
  onSave: (chain: string[]) => void;
}) {
  const { t } = useApp();
  // Premier profil, puis un repli : la chaîne de l'API en accepte jusqu'à cinq.
  const [first, setFirst] = useState(chain[0] ?? "");
  const [fallback, setFallback] = useState(chain[1] ?? "");
  const [label, help] = {
    qualification: [t.taskQualification, t.taskQualificationHelp],
    fix_generation: [t.taskFix, t.taskFixHelp],
    review: [t.taskReview, t.taskReviewHelp],
    data_analysis: [t.taskDataAnalysis, t.taskDataAnalysisHelp],
    explanation: [t.taskExplanation, t.taskExplanationHelp],
    embeddings: [t.taskEmbeddings, t.taskEmbeddingsHelp],
  }[task];
  const active = chain.some((id) => profiles.some((p) => p.id === id));
  const changed = first !== (chain[0] ?? "") || fallback !== (chain[1] ?? "");
  // Un profil retiré de la vérification reste visible dans la chaîne, signalé inactif.
  const options = (exclude?: string) =>
    all
      .filter((p) => p.id !== exclude && (p.enabled || chain.includes(p.id)))
      .map((p) => (
        <option key={p.id} value={p.id} disabled={!p.enabled}>
          {p.enabled ? p.name : `${p.name} (${t.notVerified})`}
        </option>
      ));
  return (
    <li className="grid gap-3 px-4 py-3 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-center">
      <div className="min-w-0 space-y-0.5">
        <p className="flex items-center gap-2 text-sm font-medium">
          <StateDot state={active ? "ok" : "error"} />
          {label}
          {!active && <span className="text-xs font-normal text-red-700 dark:text-red-400">{t.noActiveModel}</span>}
        </p>
        <p className="pl-4 text-xs text-muted">{help}</p>
      </div>
      <div className="flex flex-wrap items-center gap-2 pl-4 text-sm lg:pl-0">
        <select
          className={`${input} w-48`}
          aria-label={label}
          value={first}
          disabled={busy || profiles.length === 0}
          onChange={(e) => setFirst(e.target.value)}
        >
          <option value="">{t.deterministicOnly}</option>
          {options()}
        </select>
        <span className="text-xs text-muted">{t.relay}</span>
        <select
          className={`${input} w-40`}
          aria-label={`${label} : ${t.relay}`}
          value={fallback}
          disabled={busy || !first}
          onChange={(e) => setFallback(e.target.value)}
        >
          <option value="">{t.none}</option>
          {options(first)}
        </select>
        <button
          type="button"
          className={changed ? primary : button}
          disabled={busy || !changed}
          onClick={() => onSave([first, fallback].filter(Boolean))}
        >
          {t.save}
        </button>
      </div>
    </li>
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
                {LOCAL_SERVERS[p] ? `${PROVIDER_LABELS[p]} (${t.localServer})` : PROVIDER_LABELS[p]}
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
        <div className="rounded-lg bg-surface-muted/60 p-3 text-sm text-muted">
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
