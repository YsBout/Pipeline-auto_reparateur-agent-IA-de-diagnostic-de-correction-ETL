-- Connecteurs d'orchestrateurs et de sources (F-03, F-07), avec sondes de santé (chapitre 11).

create table app.connectors (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  kind text not null check (kind in ('airflow', 'postgres')),
  name text not null check (length(name) between 1 and 100),
  -- Paramètres non secrets (URL, version d'API, utilisateur…). Les secrets vont au coffre.
  config jsonb not null default '{}',
  secret_name text,
  health text not null default 'unknown' check (health in ('unknown', 'ok', 'error')),
  last_checked_at timestamptz,
  last_error text,
  -- Scrutation : runs terminés après cet instant pas encore lus.
  poll_cursor timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (tenant_id, name),
  unique (tenant_id, id)
);

alter table app.connectors enable row level security;

create policy tenant_isolation on app.connectors to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update, delete on app.connectors to autorepair_app;

alter table app.pipelines
  add column connector_id uuid,
  add constraint pipelines_connector_fk foreign key (tenant_id, connector_id)
    references app.connectors (tenant_id, id) on delete set null (connector_id);

-- Scrutation planifiée : connecteurs d'orchestrateur ayant au moins un pipeline rattaché,
-- tous tenants confondus. Ne renvoie que des identifiants.
create function app.connectors_to_poll(p_kind text, p_limit integer)
returns table (tenant_id uuid, connector_id uuid)
language sql
security definer
set search_path = ''
as $$
  select c.tenant_id, c.id
  from app.connectors c
  join app.tenants t on t.id = c.tenant_id
  where c.kind = p_kind
    and not t.agent_paused
    and exists (select 1 from app.pipelines p where p.tenant_id = c.tenant_id and p.connector_id = c.id)
  order by c.last_checked_at nulls first
  limit p_limit
$$;

revoke all on function app.connectors_to_poll(text, integer) from public;
grant execute on function app.connectors_to_poll(text, integer) to autorepair_app;
