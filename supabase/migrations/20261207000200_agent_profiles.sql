-- Système multi-agent (docs/SYSTEME_MULTI_AGENT.md), étape 5 : profils d'agent par pipeline.
-- Un profil nommé fixe le moteur de l'agent et ses agents spécialisés ; affecté à un pipeline,
-- il remplace pour ce pipeline les réglages du tenant. Sans profil : réglages du tenant, comme
-- avant. Supprimer un profil remet ses pipelines sur les réglages du tenant.

create table app.agent_profiles (
  id uuid not null default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  name text not null check (char_length(name) between 1 and 80),
  agent_engine text not null default 'state_graph' check (agent_engine in ('state_graph', 'llm')),
  specialist_agents text[] not null default '{}'
    check (specialist_agents <@ array['reviewer', 'data_analyst', 'category_fixers']::text[]),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (id),
  unique (tenant_id, id),
  unique (tenant_id, name)
);

alter table app.agent_profiles enable row level security;

create policy tenant_isolation on app.agent_profiles to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update, delete on app.agent_profiles to autorepair_app;

alter table app.pipelines add column agent_profile_id uuid;
alter table app.pipelines
  add constraint pipelines_agent_profile_fk
    foreign key (tenant_id, agent_profile_id)
    references app.agent_profiles (tenant_id, id)
    on delete set null (agent_profile_id);
