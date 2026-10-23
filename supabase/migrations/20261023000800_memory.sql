-- Mémoire d'incidents par tenant (chapitre 4 étape 3, F-28).
-- Chaque incident clos y laisse sa signature, son diagnostic, son correctif et son issue.
-- La recherche est toujours filtrée par tenant : la mémoire d'un client n'en alimente
-- jamais une autre (chapitre 7).

create table app.incident_memories (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  incident_id uuid,
  signature text not null,
  category text not null,
  subcategory text,
  -- Résumé nettoyé (sans données brutes) : erreur normalisée et cause.
  summary text not null,
  fix jsonb,
  outcome text not null check (outcome in ('fixed', 'rejected', 'failed')),
  feedback text check (feedback in ('good', 'bad')),
  -- Dimension libre : le modèle d'embeddings est choisi par le client et peut changer
  -- (réindexation en tâche de fond, chapitre 5). Chaque vecteur porte son modèle.
  embedding extensions.vector,
  embedding_model text,
  created_at timestamptz not null default now(),
  check ((embedding is null) = (embedding_model is null)),
  foreign key (tenant_id, incident_id) references app.incidents (tenant_id, id) on delete set null (incident_id)
);
create index incident_memories_signature_idx on app.incident_memories (tenant_id, signature);
create index incident_memories_category_idx
  on app.incident_memories (tenant_id, category, subcategory);

alter table app.incident_memories enable row level security;

create policy tenant_isolation on app.incident_memories to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update, delete on app.incident_memories to autorepair_app;
