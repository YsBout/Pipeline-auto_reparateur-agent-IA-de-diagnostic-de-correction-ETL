-- Lignée OpenLineage (F-31) : arêtes job -> jeu de données lues dans les événements reçus,
-- pour l'analyse d'impact en aval d'une panne, au-delà du seul projet dbt (F-17).

create table app.lineage_edges (
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  job_namespace text not null check (length(job_namespace) between 1 and 500),
  job_name text not null check (length(job_name) between 1 and 500),
  dataset_namespace text not null check (length(dataset_namespace) between 1 and 500),
  dataset_name text not null check (length(dataset_name) between 1 and 500),
  direction text not null check (direction in ('input', 'output')),
  first_seen_at timestamptz not null default now(),
  last_seen_at timestamptz not null default now(),
  primary key (tenant_id, job_namespace, job_name, dataset_namespace, dataset_name, direction)
);

create index lineage_edges_dataset_idx
  on app.lineage_edges (tenant_id, dataset_namespace, dataset_name, direction);

alter table app.lineage_edges enable row level security;

create policy tenant_isolation on app.lineage_edges to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update, delete on app.lineage_edges to autorepair_app;
