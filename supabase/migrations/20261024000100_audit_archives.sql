-- Copie du journal d'audit vers un stockage objet verrouillé en écriture (chapitre 7, F-33).
-- Chaque lot exporté est consigné ici ; le lot suivant doit reprendre la chaîne exactement là
-- où celui-ci s'arrête (empreinte du dernier événement).

create table app.audit_archives (
  tenant_id uuid not null references app.tenants (id),
  from_seq bigint not null,
  to_seq bigint not null check (to_seq >= from_seq),
  object_key text not null,
  sha256 text not null check (sha256 ~ '^[0-9a-f]{64}$'),
  -- Empreinte (hex) du dernier événement du lot : point de reprise de la chaîne.
  last_hash text not null,
  archive text not null,
  retain_until timestamptz not null,
  archived_at timestamptz not null default now(),
  primary key (tenant_id, from_seq),
  unique (tenant_id, to_seq)
);

alter table app.audit_archives enable row level security;

create policy tenant_isolation on app.audit_archives to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

-- Ajout seul, comme le journal lui-même.
grant select, insert on app.audit_archives to autorepair_app;

-- Tenants dont le journal a des événements pas encore copiés.
create function app.tenants_with_unarchived_audit(p_limit integer)
returns table (tenant_id uuid)
language sql
security definer
set search_path = ''
as $$
  select e.tenant_id
  from app.audit_events e
  group by e.tenant_id
  having max(e.seq) > coalesce(
    (select max(a.to_seq) from app.audit_archives a where a.tenant_id = e.tenant_id), 0)
  limit p_limit
$$;

revoke all on function app.tenants_with_unarchived_audit(integer) from public;
grant execute on function app.tenants_with_unarchived_audit(integer) to autorepair_app;

-- L'effacement d'un tenant garde le registre des copies, comme le journal (5 ans).
create or replace function app.erase_tenant(p_tenant_id uuid) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_table text;
  v_removed integer := 0;
  v_count integer;
  v_pending text[];
  v_pass integer := 0;
begin
  if not exists (
    select 1 from app.tenants
    where id = p_tenant_id and deletion_scheduled_for <= now() and erased_at is null
  ) then
    raise exception 'suppression non programmée ou déjà faite' using errcode = '42501';
  end if;

  select array_agg(c.table_name::text order by c.table_name) into v_pending
  from information_schema.columns c
  join information_schema.tables t
    on t.table_schema = c.table_schema and t.table_name = c.table_name
  where c.table_schema = 'app' and c.column_name = 'tenant_id'
    and t.table_type = 'BASE TABLE'
    and c.table_name not in ('audit_events', 'audit_archives', 'tenants');

  -- Les clés étrangères sans cascade imposent un ordre : on recommence tant qu'il reste
  -- des tables, chaque passe supprimant ce qui ne dépend plus de rien.
  while cardinality(v_pending) > 0 loop
    v_pass := v_pass + 1;
    if v_pass > 20 then
      raise exception 'effacement impossible : dépendances circulaires sur %', v_pending;
    end if;
    foreach v_table in array v_pending loop
      begin
        execute format('delete from app.%I where tenant_id = $1', v_table) using p_tenant_id;
        get diagnostics v_count = row_count;
        v_removed := v_removed + v_count;
        v_pending := array_remove(v_pending, v_table);
      exception when foreign_key_violation then
        null;
      end;
    end loop;
  end loop;

  update app.tenants
  set name = 'Tenant supprimé', slug = 'supprime-' || replace(id::text, '-', ''),
      agent_paused = true, erased_at = now()
  where id = p_tenant_id;

  insert into app.audit_events (tenant_id, actor_type, action, object_type, object_id, data)
  values (p_tenant_id, 'system', 'tenant.erased', 'tenant', p_tenant_id::text,
          jsonb_build_object('rows', v_removed));
  return v_removed;
end
$$;

revoke all on function app.erase_tenant(uuid) from public;
grant execute on function app.erase_tenant(uuid) to autorepair_app;
