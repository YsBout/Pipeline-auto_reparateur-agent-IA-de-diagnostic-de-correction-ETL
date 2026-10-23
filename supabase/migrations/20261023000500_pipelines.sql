-- Pipelines surveillés, niveau d'autonomie et arrêt d'urgence (chapitre 4, F-26, F-27).

-- Arrêt d'urgence de l'agent pour tout le tenant.
alter table app.tenants add column agent_paused boolean not null default false;

create table app.pipelines (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  name text not null check (length(name) between 1 and 200),
  orchestrator text not null
    check (orchestrator in ('airflow', 'prefect', 'dagster', 'dbt', 'webhook')),
  -- Identifiant côté orchestrateur (DAG, flow, job dbt…).
  external_id text not null check (length(external_id) between 1 and 500),
  -- Dépôt Git du pipeline (F-06), renseigné à la connexion du dépôt.
  repository text,
  -- 0 observation, 1 suggestion (défaut), 2 validation allégée, 3 auto-application.
  autonomy_level smallint not null default 1 check (autonomy_level between 0 and 3),
  -- Arrêt d'urgence propre au pipeline.
  agent_paused boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (tenant_id, orchestrator, external_id),
  unique (tenant_id, id)
);

alter table app.pipelines enable row level security;

create policy tenant_isolation on app.pipelines to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update, delete on app.pipelines to autorepair_app;
