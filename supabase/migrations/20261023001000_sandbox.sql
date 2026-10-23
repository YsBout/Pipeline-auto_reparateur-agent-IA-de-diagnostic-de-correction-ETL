-- Échantillons de données et rapports de test en sandbox (chapitre 4 étape 5, F-18 à F-20).

alter table app.runs add constraint runs_tenant_id_id_key unique (tenant_id, id);
alter table app.fixes add constraint fixes_tenant_id_id_key unique (tenant_id, id);

-- Échantillon des données fautives reçu avec le run. Temporaire : à supprimer à la clôture
-- de l'incident (chapitre 8), sauf conservation demandée par le tenant.
create table app.run_samples (
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  run_id uuid not null,
  table_name text not null,
  columns jsonb not null,
  rows jsonb not null,
  created_at timestamptz not null default now(),
  primary key (tenant_id, run_id, table_name),
  foreign key (tenant_id, run_id) references app.runs (tenant_id, id) on delete cascade
);

-- Rapport de preuve joint au correctif (F-20).
create table app.test_reports (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  fix_id uuid not null,
  runner text not null,
  image text not null,
  passed boolean not null,
  checks jsonb not null default '[]',
  inputs jsonb not null default '{}',
  outputs jsonb not null default '{}',
  metrics jsonb not null default '{}',
  error text,
  created_at timestamptz not null default now(),
  foreign key (tenant_id, fix_id) references app.fixes (tenant_id, id) on delete cascade
);
create index test_reports_fix_idx on app.test_reports (tenant_id, fix_id, created_at desc);

alter table app.run_samples enable row level security;
alter table app.test_reports enable row level security;

create policy tenant_isolation on app.run_samples to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

create policy tenant_isolation on app.test_reports to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, delete on app.run_samples to autorepair_app;
grant select, insert on app.test_reports to autorepair_app;
