-- Détection : exécutions reçues et incidents (chapitre 4 étape 1, F-05, F-08, F-09).

create table app.incidents (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  pipeline_id uuid not null,
  status text not null default 'open'
    check (status in ('open', 'diagnosed', 'awaiting_validation', 'resolved', 'rejected')),
  -- Empreinte de l'erreur à la détection : sert au dédoublonnage des alertes (F-08).
  detection_signature text not null,
  error_type text,
  error_message text not null,
  traceback text,
  task_id text,
  dataset text,
  occurrences integer not null default 1 check (occurrences > 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  resolved_at timestamptz,
  unique (tenant_id, id),
  foreign key (tenant_id, pipeline_id) references app.pipelines (tenant_id, id) on delete cascade
);

-- Un seul incident ouvert par pipeline et par signature : les échecs répétés s'y ajoutent.
create unique index incidents_open_signature_idx
  on app.incidents (tenant_id, pipeline_id, detection_signature)
  where status in ('open', 'diagnosed', 'awaiting_validation');
create index incidents_tenant_status_idx on app.incidents (tenant_id, status, created_at desc);

create table app.runs (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  pipeline_id uuid not null,
  incident_id uuid,
  external_run_id text not null check (length(external_run_id) between 1 and 500),
  status text not null check (status in ('failed', 'succeeded')),
  task_id text,
  started_at timestamptz,
  finished_at timestamptz,
  received_at timestamptz not null default now(),
  -- Extrait borné des logs (fin du fichier) ; conservation 90 jours (chapitre 7).
  logs text,
  logs_truncated boolean not null default false,
  context jsonb not null default '{}',
  -- Un orchestrateur qui renvoie le même run ne crée pas de doublon.
  unique (tenant_id, pipeline_id, external_run_id),
  foreign key (tenant_id, pipeline_id) references app.pipelines (tenant_id, id) on delete cascade,
  foreign key (tenant_id, incident_id) references app.incidents (tenant_id, id) on delete set null
);
create index runs_incident_idx on app.runs (tenant_id, incident_id);

alter table app.incidents enable row level security;
alter table app.runs enable row level security;

create policy tenant_isolation on app.incidents to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

create policy tenant_isolation on app.runs to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update on app.incidents, app.runs to autorepair_app;
