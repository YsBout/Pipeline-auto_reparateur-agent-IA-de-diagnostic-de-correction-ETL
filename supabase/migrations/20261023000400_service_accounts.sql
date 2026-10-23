-- Comptes de service et clés d'API (chapitre 2, F-35).
-- Un compte de service porte un sous-ensemble de permissions ; ses clés ont toujours une
-- date d'expiration. Seule l'empreinte SHA-256 du secret est stockée.

create table app.service_accounts (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  name text not null check (length(name) between 1 and 100),
  permissions text[] not null default '{}',
  created_by uuid references app.users (id) on delete set null,
  created_at timestamptz not null default now(),
  disabled_at timestamptz,
  unique (tenant_id, name),
  unique (tenant_id, id)
);

create table app.api_keys (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  service_account_id uuid not null,
  prefix text not null unique check (prefix ~ '^[0-9a-f]{12}$'),
  secret_hash bytea not null,
  expires_at timestamptz not null,
  revoked_at timestamptz,
  last_used_at timestamptz,
  created_by uuid references app.users (id) on delete set null,
  created_at timestamptz not null default now(),
  foreign key (tenant_id, service_account_id)
    references app.service_accounts (tenant_id, id) on delete cascade
);
create index api_keys_service_account_idx on app.api_keys (tenant_id, service_account_id);

alter table app.service_accounts enable row level security;
alter table app.api_keys enable row level security;

create policy tenant_isolation on app.service_accounts to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

create policy tenant_isolation on app.api_keys to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update on app.service_accounts, app.api_keys to autorepair_app;

-- Authentification d'une clé : le tenant n'est pas encore connu, la fonction lit hors RLS
-- et ne renvoie une ligne que pour une clé valide, non révoquée, non expirée, d'un compte actif.
create function app.authenticate_api_key(p_prefix text, p_secret_hash bytea)
returns table (tenant_id uuid, service_account_id uuid, api_key_id uuid, permissions text[])
language sql
security definer
set search_path = ''
as $$
  update app.api_keys k
  set last_used_at = now()
  from app.service_accounts sa
  where k.prefix = p_prefix
    and k.secret_hash = p_secret_hash
    and k.revoked_at is null
    and k.expires_at > now()
    and sa.tenant_id = k.tenant_id
    and sa.id = k.service_account_id
    and sa.disabled_at is null
  returning k.tenant_id, k.service_account_id, k.id, sa.permissions
$$;

revoke all on function app.authenticate_api_key(text, bytea) from public;
grant execute on function app.authenticate_api_key(text, bytea) to autorepair_app;

-- Nouvelle permission d'ingestion des événements, ajoutée aux rôles intégrés existants.
update app.roles
set permissions = array_append(permissions, 'events:ingest')
where builtin and key in ('owner', 'admin') and not ('events:ingest' = any (permissions));
