-- Contrats de données (F-10) : schéma attendu des tables lues par un pipeline, comparé
-- régulièrement au schéma réel de sa source pour signaler une dérive avant la panne.

create table app.data_contracts (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  pipeline_id uuid not null,
  -- Table lue, `schéma.table` ou `table` (schéma par défaut de la source).
  relation text not null check (relation ~ '^[A-Za-z_][\w$]{0,62}(\.[A-Za-z_][\w$]{0,62})?$'),
  -- Colonnes attendues, dans l'ordre : [{"name": …, "type": …}].
  columns jsonb not null check (jsonb_typeof(columns) = 'array'),
  -- Dernière comparaison : écarts constatés (null : conforme ou pas encore vérifié).
  drift jsonb,
  last_checked_at timestamptz,
  created_by uuid,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (tenant_id, pipeline_id, relation),
  foreign key (tenant_id, pipeline_id) references app.pipelines (tenant_id, id) on delete cascade
);

alter table app.data_contracts enable row level security;

create policy tenant_isolation on app.data_contracts to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update, delete on app.data_contracts to autorepair_app;

-- Vérification planifiée : tenants ayant au moins un contrat, agent actif. Identifiants seuls.
create function app.tenants_with_contracts(p_limit integer)
returns table (tenant_id uuid)
language sql
security definer
set search_path = ''
as $$
  select t.id
  from app.tenants t
  where not t.agent_paused
    and exists (select 1 from app.data_contracts c where c.tenant_id = t.id)
  order by t.id
  limit p_limit
$$;

revoke all on function app.tenants_with_contracts(integer) from public;
grant execute on function app.tenants_with_contracts(integer) to autorepair_app;
