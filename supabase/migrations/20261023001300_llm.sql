-- Configuration du LLM par le client (chapitre 5) : profils, affectation par tâche, appels.
-- La plateforme ne détient aucune clé : chaque profil référence un secret du tenant.

create table app.llm_profiles (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  name text not null check (length(name) between 1 and 100),
  provider text not null check (provider in (
    'openai', 'anthropic', 'gemini', 'mistral', 'cohere', 'azure', 'bedrock', 'vertex_ai',
    'openrouter', 'openai_compatible'
  )),
  model text not null check (length(model) between 1 and 200),
  base_url text,
  -- Nom du secret (coffre du tenant) ; nul quand le fournisseur passe par un rôle cloud.
  secret_name text,
  temperature numeric(3, 2) not null default 0 check (temperature between 0 and 2),
  max_tokens integer not null default 4000 check (max_tokens between 1 and 200000),
  timeout_seconds integer not null default 60 check (timeout_seconds between 1 and 600),
  max_retries integer not null default 2 check (max_retries between 0 and 5),
  monthly_token_budget bigint check (monthly_token_budget > 0),
  monthly_cost_budget numeric(12, 2) check (monthly_cost_budget > 0),
  requests_per_minute integer check (requests_per_minute > 0),
  -- Niveau d'envoi des données : métadonnées, échantillon masqué (défaut), échantillon brut.
  privacy_level text not null default 'masked' check (privacy_level in ('metadata', 'masked', 'raw')),
  raw_confirmed_by uuid references app.users (id) on delete set null,
  -- Conservation des prompts et des réponses : 30 jours ou rétention zéro (métriques seules).
  retention text not null default '30d' check (retention in ('30d', 'zero')),
  enabled boolean not null default false,
  verified_at timestamptz,
  verification jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (tenant_id, name),
  unique (tenant_id, id),
  -- L'échantillon brut exige la confirmation explicite d'un administrateur (chapitre 5).
  check (privacy_level <> 'raw' or raw_confirmed_by is not null)
);

-- Profil relié à chaque tâche, dans l'ordre de la chaîne de repli.
create table app.llm_assignments (
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  task text not null check (task in ('qualification', 'fix_generation', 'explanation', 'embeddings')),
  position smallint not null check (position between 0 and 4),
  profile_id uuid not null,
  primary key (tenant_id, task, position),
  foreign key (tenant_id, profile_id) references app.llm_profiles (tenant_id, id) on delete cascade
);

-- Chaque appel est mesuré (chapitre 5, F-34) ; prompt et réponse selon la rétention du profil.
create table app.llm_calls (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  profile_id uuid,
  task text not null,
  incident_id uuid,
  status text not null check (status in ('ok', 'error', 'invalid_output', 'budget_exceeded', 'rate_limited')),
  prompt_tokens integer not null default 0,
  completion_tokens integer not null default 0,
  cost numeric(12, 6) not null default 0,
  latency_ms integer not null default 0,
  error text,
  prompt jsonb,
  response text,
  created_at timestamptz not null default now(),
  foreign key (tenant_id, profile_id) references app.llm_profiles (tenant_id, id) on delete set null (profile_id)
);
create index llm_calls_profile_month_idx on app.llm_calls (tenant_id, profile_id, created_at);

alter table app.llm_profiles enable row level security;
alter table app.llm_assignments enable row level security;
alter table app.llm_calls enable row level security;

create policy tenant_isolation on app.llm_profiles to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());
create policy tenant_isolation on app.llm_assignments to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());
create policy tenant_isolation on app.llm_calls to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update, delete on app.llm_profiles, app.llm_assignments to autorepair_app;
grant select, insert on app.llm_calls to autorepair_app;
