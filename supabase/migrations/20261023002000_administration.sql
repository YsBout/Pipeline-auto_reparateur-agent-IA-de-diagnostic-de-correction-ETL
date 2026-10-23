-- Espace d'administration (F-38) : politiques du tenant, durées de conservation raccourcies
-- par le tenant (chapitre 7), suppression programmée des données du tenant (RGPD, chapitre 8).

-- La facturation est hors périmètre : le plan du tenant disparaît.
alter table app.tenants drop column plan;

-- Un run survit à son incident (90 jours contre 24 mois) : seul `incident_id` passe à null,
-- jamais `tenant_id`.
alter table app.runs drop constraint runs_tenant_id_incident_id_fkey;
alter table app.runs add constraint runs_tenant_id_incident_id_fkey
  foreign key (tenant_id, incident_id) references app.incidents (tenant_id, id)
  on delete set null (incident_id);

-- Export des données du tenant (droit d'accès et de portabilité) : réservé au propriétaire.
update app.roles set permissions = array_append(permissions, 'data:export')
where key = 'owner' and builtin and not ('data:export' = any(permissions));

-- Politique du tenant. Absente : valeurs par défaut du cahier des charges.
create table app.tenant_policies (
  tenant_id uuid primary key references app.tenants (id) on delete cascade,
  -- Seuil de confiance et rayon d'impact au-delà desquels un correctif n'est pas soumis.
  min_fix_confidence numeric(4, 3) not null default 0 check (min_fix_confidence between 0 and 1),
  max_changed_files integer not null default 10 check (max_changed_files between 1 and 100),
  -- Colonnes marquées sensibles, masquées en plus de la détection automatique (F-12).
  sensitive_columns text[] not null default '{}' check (cardinality(sensitive_columns) <= 500),
  -- Conserver les échantillons après la clôture de l'incident (30 jours au plus).
  keep_samples boolean not null default false,
  -- Durées de conservation : des valeurs par défaut que le tenant peut seulement raccourcir.
  runs_retention_days integer not null default 90 check (runs_retention_days between 1 and 90),
  samples_retention_days integer not null default 30
    check (samples_retention_days between 1 and 30),
  incidents_retention_days integer not null default 730
    check (incidents_retention_days between 30 and 730),
  updated_at timestamptz not null default now()
);

alter table app.tenant_policies enable row level security;

create policy tenant_isolation on app.tenant_policies to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update on app.tenant_policies to autorepair_app;

-- Suppression du tenant : demandée par le propriétaire, exécutée après un délai de grâce
-- pendant lequel elle peut être annulée. Le journal d'audit est conservé 5 ans.
alter table app.tenants
  add column deletion_requested_at timestamptz,
  add column deletion_scheduled_for timestamptz,
  add column erased_at timestamptz;

create function app.tenants_due_for_erasure(p_limit integer)
returns table (tenant_id uuid)
language sql
security definer
set search_path = ''
as $$
  select t.id from app.tenants t
  where t.deletion_scheduled_for <= now() and t.erased_at is null
  order by t.deletion_scheduled_for
  limit p_limit
$$;

revoke all on function app.tenants_due_for_erasure(integer) from public;
grant execute on function app.tenants_due_for_erasure(integer) to autorepair_app;

-- Efface toutes les données du tenant, sauf le journal d'audit (ajout seul, 5 ans), qui garde
-- la trace des décisions. Les tables sont parcourues par le catalogue : une table ajoutée plus
-- tard est couverte sans modifier cette fonction. Les clés de chiffrement du tenant sont
-- détruites avec ses secrets.
create function app.erase_tenant(p_tenant_id uuid) returns integer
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
    and c.table_name not in ('audit_events', 'tenants');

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

-- Purge planifiée : durées du tenant quand il les a raccourcies ; incidents clos au-delà de
-- leur durée, sauf ceux qui portent une validation de moins de 5 ans (chapitre 7).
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

  delete from app.run_samples s
  where s.created_at < now() - make_interval(days => coalesce(
    (select p.samples_retention_days from app.tenant_policies p where p.tenant_id = s.tenant_id),
    30));
  get diagnostics v_count = row_count;
  item := 'run_samples'; removed := v_count; return next;

  delete from app.run_files f
  where f.created_at < now() - make_interval(days => coalesce(
    (select p.samples_retention_days from app.tenant_policies p where p.tenant_id = f.tenant_id),
    30));
  get diagnostics v_count = row_count;
  item := 'run_files'; removed := v_count; return next;

  delete from app.runs r
  where r.received_at < now() - make_interval(days => coalesce(
    (select p.runs_retention_days from app.tenant_policies p where p.tenant_id = r.tenant_id),
    90));
  get diagnostics v_count = row_count;
  item := 'runs'; removed := v_count; return next;

  delete from app.incidents i
  where i.status in ('resolved', 'rejected')
    and coalesce(i.resolved_at, i.updated_at) < now() - make_interval(days => coalesce(
      (select p.incidents_retention_days from app.tenant_policies p
       where p.tenant_id = i.tenant_id),
      730))
    and not exists (
      select 1 from app.fixes f
      join app.validations v on v.tenant_id = f.tenant_id and v.fix_id = f.id
      where f.tenant_id = i.tenant_id and f.incident_id = i.id
        and v.created_at > now() - interval '5 years'
    );
  get diagnostics v_count = row_count;
  item := 'incidents'; removed := v_count; return next;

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
