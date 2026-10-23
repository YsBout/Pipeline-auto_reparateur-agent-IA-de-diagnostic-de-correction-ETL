-- Échantillons de fichiers bruts (F-07, F-14) : les premiers octets d'un fichier lu par le run
-- en échec, tels quels, pour diagnostiquer et prouver un correctif d'encodage. Temporaires,
-- comme les échantillons de tables : supprimés à la clôture de l'incident, 30 jours au plus.

create table app.run_files (
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  run_id uuid not null,
  name text not null check (length(name) between 1 and 200),
  content bytea not null check (octet_length(content) between 1 and 1048576),
  created_at timestamptz not null default now(),
  primary key (tenant_id, run_id, name),
  foreign key (tenant_id, run_id) references app.runs (tenant_id, id) on delete cascade
);

alter table app.run_files enable row level security;

create policy tenant_isolation on app.run_files to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, delete on app.run_files to autorepair_app;

-- La purge planifiée couvre aussi les fichiers.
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
end
$$;

revoke all on function app.purge_expired() from public;
grant execute on function app.purge_expired() to autorepair_app;
