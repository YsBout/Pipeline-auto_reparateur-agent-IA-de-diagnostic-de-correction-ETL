-- Correctifs proposés par l'agent (chapitre 4 étape 4, F-14, F-16) et reprise des incidents.

alter table app.diagnoses add constraint diagnoses_tenant_id_id_key unique (tenant_id, id);

create table app.fixes (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  incident_id uuid not null,
  diagnosis_id uuid,
  attempt integer not null default 1 check (attempt between 1 and 3),
  origin text not null check (origin in ('rule', 'memory', 'llm')),
  rule_id text,
  form text not null check (form in ('code', 'mapping', 'quarantine')),
  summary text not null,
  diff text not null,
  -- Contenu complet des fichiers modifiés, pour la sandbox puis la Pull Request.
  changes jsonb not null,
  confidence numeric(4, 3) not null check (confidence between 0 and 1),
  notes text[] not null default '{}',
  parameters jsonb not null default '{}',
  status text not null default 'proposed' check (status in (
    'proposed', 'tested', 'test_failed', 'submitted', 'approved', 'rejected', 'applied',
    'rolled_back'
  )),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (tenant_id, incident_id, attempt),
  foreign key (tenant_id, incident_id) references app.incidents (tenant_id, id) on delete cascade,
  foreign key (tenant_id, diagnosis_id) references app.diagnoses (tenant_id, id)
);

alter table app.fixes enable row level security;

create policy tenant_isolation on app.fixes to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update on app.fixes to autorepair_app;

-- Reprise : incidents restés ouverts sans qualification (publication perdue, agent remis
-- en marche après un arrêt d'urgence). Ne renvoie que des identifiants, pour relancer l'agent.
create function app.stalled_incidents(p_older_than interval, p_limit integer)
returns table (tenant_id uuid, incident_id uuid)
language sql
security definer
set search_path = ''
as $$
  select i.tenant_id, i.id
  from app.incidents i
  join app.pipelines p on p.tenant_id = i.tenant_id and p.id = i.pipeline_id
  join app.tenants t on t.id = i.tenant_id
  where i.status = 'open'
    and i.updated_at < now() - p_older_than
    and i.created_at > now() - interval '1 day'
    and not t.agent_paused
    and not p.agent_paused
  order by i.created_at
  limit p_limit
$$;

revoke all on function app.stalled_incidents(interval, integer) from public;
grant execute on function app.stalled_incidents(interval, integer) to autorepair_app;
