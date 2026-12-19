-- Profils d'agent (docs/SYSTEME_MULTI_AGENT.md) : modèles LLM propres à un profil, tâche par
-- tâche. Sans choix pour une tâche, la chaîne du tenant s'applique, comme avant ; avec un choix,
-- la chaîne du tenant reste en repli. Les embeddings ne se choisissent pas par profil : la
-- mémoire d'incidents compare des vecteurs d'un seul et même modèle.

create table app.agent_profile_models (
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  agent_profile_id uuid not null,
  task text not null check (
    task in ('qualification', 'data_analysis', 'fix_generation', 'review', 'explanation')
  ),
  position smallint not null check (position between 0 and 4),
  profile_id uuid not null,
  primary key (tenant_id, agent_profile_id, task, position),
  foreign key (tenant_id, agent_profile_id)
    references app.agent_profiles (tenant_id, id) on delete cascade,
  foreign key (tenant_id, profile_id) references app.llm_profiles (tenant_id, id) on delete cascade
);

alter table app.agent_profile_models enable row level security;

create policy tenant_isolation on app.agent_profile_models to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update, delete on app.agent_profile_models to autorepair_app;
