-- Qualification et diagnostic des incidents (chapitre 4 étape 2, F-11, F-13).

alter table app.incidents
  add column category text check (
    category in ('schema', 'format', 'values', 'duplicates', 'encoding', 'constraint', 'unknown')
  ),
  -- Signature normalisée après qualification : clé de recherche dans la mémoire d'incidents.
  add column signature text;

create index incidents_signature_idx on app.incidents (tenant_id, signature);

create table app.diagnoses (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  incident_id uuid not null,
  category text not null check (
    category in ('schema', 'format', 'values', 'duplicates', 'encoding', 'constraint', 'unknown')
  ),
  subcategory text,
  signature text not null,
  -- Cause probable en langage clair, destinée aux humains.
  cause text not null,
  confidence numeric(4, 3) not null check (confidence between 0 and 1),
  evidence jsonb not null default '{}',
  method text not null check (method in ('rules', 'llm')),
  rule_id text,
  created_at timestamptz not null default now(),
  foreign key (tenant_id, incident_id) references app.incidents (tenant_id, id) on delete cascade
);
create index diagnoses_incident_idx on app.diagnoses (tenant_id, incident_id, created_at desc);

alter table app.diagnoses enable row level security;

create policy tenant_isolation on app.diagnoses to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert on app.diagnoses to autorepair_app;
