-- Provisionnement SCIM 2.0 (F-02) : l'annuaire de l'entreprise (Entra ID, Okta…) crée,
-- désactive et supprime les membres du tenant. Le jeton SCIM n'est gardé que par son
-- empreinte ; chaque utilisateur provisionné devient membre dès qu'il a un compte.

create table app.scim_configs (
  tenant_id uuid primary key references app.tenants (id) on delete cascade,
  token_hash bytea not null unique,
  -- Rôle donné aux membres provisionnés.
  role_id uuid not null,
  created_by uuid,
  created_at timestamptz not null default now(),
  foreign key (tenant_id, role_id) references app.roles (tenant_id, id)
);

create table app.scim_users (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  -- Adresse de connexion (userName SCIM), en minuscules.
  user_name text not null check (user_name = lower(user_name) and position('@' in user_name) > 1),
  external_id text check (length(external_id) <= 500),
  display_name text check (length(display_name) <= 300),
  active boolean not null default true,
  -- Compte rattaché, dès que l'utilisateur s'est connecté une fois.
  user_id uuid references app.users (id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (tenant_id, user_name)
);

alter table app.scim_configs enable row level security;
alter table app.scim_users enable row level security;

create policy tenant_isolation on app.scim_configs to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());
create policy tenant_isolation on app.scim_users to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update, delete on app.scim_configs, app.scim_users to autorepair_app;

-- Requête SCIM : tenant désigné par l'empreinte du jeton reçu, sans rien d'autre.
create function app.scim_tenant_for_token(p_hash bytea) returns uuid
language sql
stable
security definer
set search_path = ''
as $$
  select tenant_id from app.scim_configs where token_hash = p_hash
$$;

-- Adhésion d'un utilisateur provisionné, dans le tenant courant : créée s'il est actif et a
-- un compte, retirée s'il est désactivé. Un propriétaire n'est jamais retiré par l'annuaire.
create function app.sync_scim_user(p_scim_id uuid) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_user app.scim_users;
  v_account uuid;
  v_role uuid;
begin
  select * into v_user from app.scim_users
  where id = p_scim_id and tenant_id = app.current_tenant_id();
  if not found then
    return;
  end if;
  select id into v_account from app.users where email = v_user.user_name;
  if v_account is null then
    return;
  end if;
  update app.scim_users set user_id = v_account where id = v_user.id;
  if v_user.active then
    select role_id into v_role from app.scim_configs where tenant_id = v_user.tenant_id;
    insert into app.memberships (tenant_id, user_id, role_id)
    values (v_user.tenant_id, v_account, v_role)
    on conflict (tenant_id, user_id) do nothing;
  else
    delete from app.memberships m
    using app.roles r
    where m.tenant_id = v_user.tenant_id and m.user_id = v_account
      and r.id = m.role_id and r.key <> 'owner';
  end if;
end
$$;

-- À la connexion : adhésions des tenants qui ont provisionné l'utilisateur courant.
create function app.claim_scim_memberships() returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_user_id uuid := app.current_user_id();
  v_count integer;
begin
  if v_user_id is null then
    return 0;
  end if;
  update app.scim_users s set user_id = v_user_id
  from app.users u
  where u.id = v_user_id and s.user_name = u.email and s.user_id is null;

  insert into app.memberships (tenant_id, user_id, role_id)
  select s.tenant_id, v_user_id, c.role_id
  from app.scim_users s
  join app.scim_configs c on c.tenant_id = s.tenant_id
  where s.user_id = v_user_id and s.active
  on conflict (tenant_id, user_id) do nothing;
  get diagnostics v_count = row_count;
  return v_count;
end
$$;

revoke all on function app.scim_tenant_for_token(bytea) from public;
revoke all on function app.sync_scim_user(uuid) from public;
revoke all on function app.claim_scim_memberships() from public;
grant execute on function app.scim_tenant_for_token(bytea) to autorepair_app;
grant execute on function app.sync_scim_user(uuid) to autorepair_app;
grant execute on function app.claim_scim_memberships() to autorepair_app;
