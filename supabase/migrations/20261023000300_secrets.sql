-- Secrets des tenants : clés LLM, jetons des connecteurs (chapitres 5, 6 et 8).
-- Chiffrement par enveloppe, côté application : chaque tenant a ses propres clés de données,
-- elles-mêmes chiffrées par la clé maître (KMS). La base ne voit jamais de secret en clair.

create table app.tenant_keys (
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  version integer not null check (version > 0),
  provider text not null,
  key_ref text not null,
  wrapped_key bytea not null,
  created_at timestamptz not null default now(),
  retired_at timestamptz,
  primary key (tenant_id, version)
);

-- Une seule clé active par tenant.
create unique index tenant_keys_one_active_idx
  on app.tenant_keys (tenant_id) where retired_at is null;

create table app.secrets (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  name text not null check (name ~ '^[a-z0-9][a-z0-9_.:-]{0,127}$'),
  key_version integer not null,
  nonce bytea not null,
  ciphertext bytea not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (tenant_id, name),
  foreign key (tenant_id, key_version) references app.tenant_keys (tenant_id, version)
);

alter table app.tenant_keys enable row level security;
alter table app.secrets enable row level security;

create policy tenant_isolation on app.tenant_keys to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

create policy tenant_isolation on app.secrets to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update on app.tenant_keys to autorepair_app;
grant select, insert, update, delete on app.secrets to autorepair_app;
