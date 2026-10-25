-- Banc d'injection de pannes du client (F-36) : exécutions lancées sur ses pipelines de test,
-- avec leurs résultats (taux de réparation, fausses corrections, détail par panne).

create table app.bench_runs (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  pipeline_id uuid not null,
  status text not null default 'queued' check (status in ('queued', 'running', 'done', 'failed')),
  summary jsonb,
  error text,
  requested_by uuid,
  created_at timestamptz not null default now(),
  finished_at timestamptz,
  foreign key (tenant_id, pipeline_id) references app.pipelines (tenant_id, id) on delete cascade
);
create index bench_runs_pipeline_idx on app.bench_runs (tenant_id, pipeline_id, created_at desc);

alter table app.bench_runs enable row level security;

create policy tenant_isolation on app.bench_runs to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update on app.bench_runs to autorepair_app;
