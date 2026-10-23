-- Webhooks sortants et limites de débit de l'API (F-35, chapitre 8 « Abus de l'API »).

-- Endpoints du client. Les événements sont tirés du journal d'audit : un curseur par endpoint,
-- comme pour les notifications. Le secret de signature est au coffre, jamais réaffiché.
create table app.webhook_endpoints (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  name text not null check (length(name) between 1 and 100),
  url text not null check (url ~ '^https://' and length(url) <= 2000),
  -- Événements suivis ; vide = tous les événements publiés.
  events text[] not null default '{}',
  secret_name text not null,
  enabled boolean not null default true,
  last_seq bigint not null default 0,
  -- Échecs consécutifs et prochaine tentative (délai croissant).
  failures integer not null default 0,
  next_attempt_at timestamptz,
  disabled_reason text,
  created_at timestamptz not null default now(),
  unique (tenant_id, name),
  unique (tenant_id, id)
);

create table app.webhook_deliveries (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  endpoint_id uuid not null,
  audit_seq bigint not null,
  event text not null,
  status text not null check (status in ('delivered', 'failed')),
  response_status integer,
  error text,
  created_at timestamptz not null default now(),
  foreign key (tenant_id, endpoint_id) references app.webhook_endpoints (tenant_id, id) on delete cascade
);
create index webhook_deliveries_endpoint_idx
  on app.webhook_deliveries (tenant_id, endpoint_id, created_at desc);

-- Compteurs de requêtes par fenêtre d'une minute : utilisateur, clé d'API, tenant.
create table app.rate_counters (
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  bucket text not null check (length(bucket) <= 100),
  window_start timestamptz not null,
  hits integer not null default 0,
  primary key (tenant_id, bucket, window_start)
);

alter table app.webhook_endpoints enable row level security;
alter table app.webhook_deliveries enable row level security;
alter table app.rate_counters enable row level security;

create policy tenant_isolation on app.webhook_endpoints to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());
create policy tenant_isolation on app.webhook_deliveries to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());
create policy tenant_isolation on app.rate_counters to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update, delete on app.webhook_endpoints to autorepair_app;
grant select, insert on app.webhook_deliveries to autorepair_app;
grant select, insert, update on app.rate_counters to autorepair_app;

-- Tenants ayant au moins un endpoint actif : la distribution ne parcourt que ceux-là.
create function app.tenants_with_webhooks(p_limit integer)
returns table (tenant_id uuid)
language sql
security definer
set search_path = ''
as $$
  select distinct w.tenant_id from app.webhook_endpoints w where w.enabled limit p_limit
$$;

revoke all on function app.tenants_with_webhooks(integer) from public;
grant execute on function app.tenants_with_webhooks(integer) to autorepair_app;

-- La purge planifiée couvre aussi les compteurs (une heure) et les livraisons (30 jours).
create or replace function app.purge_expired()
returns table (item text, removed bigint)
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_count bigint;
begin
  update app.llm_calls set prompt = null, response = null
  where created_at < now() - interval '30 days' and (prompt is not null or response is not null);
  get diagnostics v_count = row_count;
  item := 'llm_prompts'; removed := v_count; return next;

  delete from app.run_samples where created_at < now() - interval '30 days';
  get diagnostics v_count = row_count;
  item := 'run_samples'; removed := v_count; return next;

  delete from app.run_files where created_at < now() - interval '30 days';
  get diagnostics v_count = row_count;
  item := 'run_files'; removed := v_count; return next;

  delete from app.runs where received_at < now() - interval '90 days';
  get diagnostics v_count = row_count;
  item := 'runs'; removed := v_count; return next;

  delete from app.webhook_deliveries where created_at < now() - interval '30 days';
  get diagnostics v_count = row_count;
  item := 'webhook_deliveries'; removed := v_count; return next;

  delete from app.rate_counters where window_start < now() - interval '1 hour';
  get diagnostics v_count = row_count;
  item := 'rate_counters'; removed := v_count; return next;
end
$$;

revoke all on function app.purge_expired() from public;
grant execute on function app.purge_expired() to autorepair_app;
