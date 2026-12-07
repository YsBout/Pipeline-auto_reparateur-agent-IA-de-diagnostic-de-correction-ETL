"use client";

import Link from "next/link";
import { useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { button, Card, ensureOk, input, primary, quietDanger, useAction } from "@/components/forms";
import { ActionError, ErrorBox } from "@/components/shell";
import { CardSkeleton } from "@/components/ui";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import type { Messages } from "@/lib/i18n";

type Profile = Schemas["AgentProfile"];
type Settings = Schemas["AgentProfileSettings"];
type Specialist = NonNullable<Settings["specialist_agents"]>[number];

const SPECIALISTS: [Specialist, keyof Messages][] = [
  ["data_analyst", "specialistDataAnalyst"],
  ["category_fixers", "specialistCategoryFixers"],
  ["reviewer", "specialistReviewer"],
];

// Profils d'agent (docs/SYSTEME_MULTI_AGENT.md, étape 5) : moteur et agents spécialisés, affectés
// pipeline par pipeline sur sa fiche. Un pipeline sans profil suit les réglages ci-dessus.
export function AgentProfiles({ tenantId }: { tenantId: string }) {
  const { t } = useApp();
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useResource(
    () =>
      Promise.all([
        api.GET("/v1/tenants/{tenant_id}/agent-profiles", { params: { path } }).then(unwrap),
        api.GET("/v1/tenants/{tenant_id}/pipelines", { params: { path } }).then(unwrap),
      ]),
    [tenantId],
  );
  const [editing, setEditing] = useState<Profile | "new" | null>(null);
  const action = useAction();
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  const [profiles, pipelines] = data;
  const names = new Map(pipelines.map((p) => [p.id, p.name]));

  return (
    <Card
      title={t.agentProfilesTitle}
      description={t.agentProfilesHelp}
      actions={
        editing === null && (
          <button type="button" className={button} onClick={() => setEditing("new")}>
            {t.newAgentProfile}
          </button>
        )
      }
    >
      {editing !== null && (
        <ProfileForm
          tenantId={tenantId}
          profile={editing === "new" ? null : editing}
          onDone={() => {
            setEditing(null);
            reload();
          }}
          onCancel={() => setEditing(null)}
        />
      )}
      {profiles.length === 0 && editing === null && <p className="text-sm text-muted">{t.noAgentProfiles}</p>}
      {profiles.length > 0 && (
        <ul className="divide-y rounded-lg border text-sm">
          {profiles.map((profile) => (
            <li key={profile.id} className="flex flex-wrap items-center gap-3 px-4 py-3">
              <span className="min-w-0 flex-1 space-y-0.5">
                <span className="block font-medium">{profile.name}</span>
                <span className="block text-xs text-muted">
                  {[
                    profile.agent_engine === "llm" ? t.agentEngineLlm : t.agentEngineStateGraph,
                    ...SPECIALISTS.filter(([key]) => profile.specialist_agents?.includes(key)).map(([, label]) => t[label]),
                  ].join(" · ")}
                </span>
                <span className="block text-xs text-muted">
                  {(profile.pipeline_ids ?? []).length === 0
                    ? t.agentProfileUnused
                    : (profile.pipeline_ids ?? []).map((id, index) => (
                        <span key={id}>
                          {index > 0 && ", "}
                          <Link className="text-foreground hover:underline" href={`/pipelines/${id}`}>
                            {names.get(id) ?? id}
                          </Link>
                        </span>
                      ))}
                </span>
              </span>
              <button type="button" className={button} disabled={action.busy} onClick={() => setEditing(profile)}>
                {t.edit}
              </button>
              <button
                type="button"
                className={quietDanger}
                disabled={action.busy}
                onClick={() =>
                  action.run(async () => {
                    ensureOk(
                      await api.DELETE("/v1/tenants/{tenant_id}/agent-profiles/{profile_id}", {
                        params: { path: { tenant_id: tenantId, profile_id: profile.id } },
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
      )}
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}

function ProfileForm({
  tenantId,
  profile,
  onDone,
  onCancel,
}: {
  tenantId: string;
  profile: Profile | null;
  onDone: () => void;
  onCancel: () => void;
}) {
  const { t } = useApp();
  const [draft, setDraft] = useState<Settings>({
    name: profile?.name ?? "",
    agent_engine: profile?.agent_engine ?? "state_graph",
    specialist_agents: profile?.specialist_agents ?? [],
  });
  const action = useAction();
  const chosen = draft.specialist_agents ?? [];
  return (
    <form
      className="space-y-3 rounded-lg border bg-surface-muted/40 p-4"
      onSubmit={(event) => {
        event.preventDefault();
        action.run(async () => {
          const path = { tenant_id: tenantId };
          unwrap(
            profile
              ? await api.PUT("/v1/tenants/{tenant_id}/agent-profiles/{profile_id}", {
                  params: { path: { ...path, profile_id: profile.id } },
                  body: draft,
                })
              : await api.POST("/v1/tenants/{tenant_id}/agent-profiles", { params: { path }, body: draft }),
          );
          onDone();
        });
      }}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1.5 text-sm">
          <span className="block font-medium">{t.agentProfileName}</span>
          <input
            className={`${input} w-full`}
            required
            maxLength={80}
            placeholder={t.agentProfileNamePlaceholder}
            value={draft.name}
            onChange={(e) => setDraft({ ...draft, name: e.target.value })}
          />
        </label>
        <label className="space-y-1.5 text-sm">
          <span className="block font-medium">{t.agentEngine}</span>
          <select
            className={`${input} w-full`}
            value={draft.agent_engine ?? "state_graph"}
            onChange={(e) => setDraft({ ...draft, agent_engine: e.target.value as Settings["agent_engine"] })}
          >
            <option value="state_graph">{t.agentEngineStateGraph}</option>
            <option value="llm">{t.agentEngineLlm}</option>
          </select>
        </label>
      </div>
      <fieldset className="space-y-1.5 text-sm">
        <legend className="mb-1 font-medium">{t.specialistsTitle}</legend>
        {SPECIALISTS.map(([key, label]) => (
          <label key={key} className="flex items-center gap-2">
            <input
              type="checkbox"
              className="size-4 accent-[var(--brand)]"
              checked={chosen.includes(key)}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  specialist_agents: e.target.checked ? [...chosen, key] : chosen.filter((k) => k !== key),
                })
              }
            />
            {t[label]}
          </label>
        ))}
      </fieldset>
      <div className="flex gap-2">
        <button type="submit" className={primary} disabled={action.busy}>
          {profile ? t.save : t.create}
        </button>
        <button type="button" className={button} onClick={onCancel}>
          {t.cancel}
        </button>
      </div>
      {action.error !== null && <ActionError error={action.error} />}
    </form>
  );
}
