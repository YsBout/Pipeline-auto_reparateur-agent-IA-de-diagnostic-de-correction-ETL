-- Notifications par e-mail et Slack, par gravité et par pipeline (F-32).
-- Elles sont tirées du journal d'audit : un curseur par canal évite tout doublon.

create table app.notification_channels (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  kind text not null check (kind in ('email', 'slack')),
  name text not null check (length(name) between 1 and 100),
  -- E-mail : destinataires. Slack : l'URL du webhook entrant est un secret, au coffre.
  recipients text[] not null default '{}',
  secret_name text,
  min_severity text not null default 'warning' check (min_severity in ('info', 'warning', 'critical')),
  -- Pipelines suivis ; vide = tous.
  pipeline_ids uuid[] not null default '{}',
  enabled boolean not null default true,
  -- Dernier événement d'audit traité par ce canal.
  last_seq bigint not null default 0,
  created_at timestamptz not null default now(),
  unique (tenant_id, name),
  unique (tenant_id, id),
  check (kind <> 'email' or cardinality(recipients) between 1 and 50),
  check (kind <> 'slack' or secret_name is not null)
);

create table app.notifications (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  channel_id uuid not null,
  audit_seq bigint not null,
  action text not null,
  status text not null check (status in ('sent', 'failed')),
  error text,
  created_at timestamptz not null default now(),
  unique (tenant_id, channel_id, audit_seq),
  foreign key (tenant_id, channel_id) references app.notification_channels (tenant_id, id) on delete cascade
);

alter table app.notification_channels enable row level security;
alter table app.notifications enable row level security;

create policy tenant_isolation on app.notification_channels to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());
create policy tenant_isolation on app.notifications to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update, delete on app.notification_channels to autorepair_app;
grant select, insert on app.notifications to autorepair_app;

-- Tenants ayant au moins un canal actif : la distribution ne parcourt que ceux-là.
create function app.tenants_with_channels(p_limit integer)
returns table (tenant_id uuid)
language sql
security definer
set search_path = ''
as $$
  select distinct c.tenant_id from app.notification_channels c where c.enabled limit p_limit
$$;

revoke all on function app.tenants_with_channels(integer) from public;
grant execute on function app.tenants_with_channels(integer) to autorepair_app;
