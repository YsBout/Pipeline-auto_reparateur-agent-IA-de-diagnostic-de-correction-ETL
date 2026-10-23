-- Connexion Git (F-06) et soumission des correctifs par Pull Request (F-22, étapes 6 et 7).

-- Installation de l'application GitHub, rattachée à un tenant après vérification que
-- l'utilisateur y a accès (autorisation OAuth pendant l'installation).
create table app.git_connections (
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  provider text not null check (provider in ('github')),
  installation_id bigint not null,
  account_login text not null,
  created_by uuid references app.users (id) on delete set null,
  created_at timestamptz not null default now(),
  primary key (tenant_id, provider)
);

alter table app.git_connections enable row level security;

create policy tenant_isolation on app.git_connections to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update, delete on app.git_connections to autorepair_app;

alter table app.fixes
  -- Révision du dépôt sur laquelle le correctif a été calculé : base de la Pull Request.
  add column base_branch text,
  add column base_revision text,
  -- Étape 6 : score de confiance et rayon d'impact.
  add column risk jsonb,
  -- Étape 7 : branche et Pull Request.
  add column branch text,
  add column pr_number integer,
  add column pr_url text;
