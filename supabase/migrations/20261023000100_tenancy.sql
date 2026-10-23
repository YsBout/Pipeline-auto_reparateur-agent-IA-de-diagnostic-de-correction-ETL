-- Comptes, tenants, rôles et isolation par Row-Level Security (chapitres 2 et 7, F-01).
--
-- L'API et les workers se connectent avec le rôle `autorepair_app`, soumis à la RLS.
-- Le contexte est fixé par transaction :
--   select set_config('app.tenant_id', '<uuid>', true), set_config('app.user_id', '<uuid>', true);
-- Sans contexte de tenant, aucune ligne métier n'est visible.

create schema app;

do $$
begin
  if not exists (select from pg_roles where rolname = 'autorepair_app') then
    create role autorepair_app nologin;
  end if;
end
$$;

grant usage on schema app to autorepair_app;
grant usage on schema extensions to autorepair_app;

-- Contexte de la transaction en cours ------------------------------------------------------

create function app.current_tenant_id() returns uuid
language sql stable
as $$ select nullif(current_setting('app.tenant_id', true), '')::uuid $$;

create function app.current_user_id() returns uuid
language sql stable
as $$ select nullif(current_setting('app.user_id', true), '')::uuid $$;

-- Tables -----------------------------------------------------------------------------------

create table app.tenants (
  id uuid primary key default gen_random_uuid(),
  name text not null check (length(name) between 1 and 200),
  slug text not null unique check (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
  plan text not null default 'free' check (plan in ('free', 'pro', 'pilot')),
  created_at timestamptz not null default now()
);

-- Identité globale : `id` est l'identifiant Supabase Auth (auth.users.id).
create table app.users (
  id uuid primary key,
  email text not null unique check (email = lower(email) and position('@' in email) > 1),
  display_name text,
  created_at timestamptz not null default now()
);

create table app.roles (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  key text not null check (key ~ '^[a-z][a-z0-9_]{1,40}$'),
  name text not null,
  permissions text[] not null default '{}',
  builtin boolean not null default false,
  created_at timestamptz not null default now(),
  unique (tenant_id, key),
  unique (tenant_id, id)
);

-- La clé étrangère composite interdit d'attribuer le rôle d'un autre tenant.
create table app.memberships (
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  user_id uuid not null references app.users (id) on delete cascade,
  role_id uuid not null,
  created_at timestamptz not null default now(),
  primary key (tenant_id, user_id),
  foreign key (tenant_id, role_id) references app.roles (tenant_id, id)
);
create index memberships_user_id_idx on app.memberships (user_id);

create table app.invitations (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  email text not null check (email = lower(email)),
  role_id uuid not null,
  token_hash bytea not null unique,
  invited_by uuid references app.users (id) on delete set null,
  expires_at timestamptz not null,
  accepted_at timestamptz,
  created_at timestamptz not null default now(),
  foreign key (tenant_id, role_id) references app.roles (tenant_id, id)
);
create index invitations_tenant_id_idx on app.invitations (tenant_id);

-- Row-Level Security -----------------------------------------------------------------------

alter table app.tenants enable row level security;
alter table app.users enable row level security;
alter table app.roles enable row level security;
alter table app.memberships enable row level security;
alter table app.invitations enable row level security;

-- Un utilisateur voit le tenant courant et les tenants dont il est membre (choix du tenant).
create policy tenant_isolation on app.tenants to autorepair_app
  using (id = app.current_tenant_id())
  with check (id = app.current_tenant_id());
create policy member_read on app.tenants for select to autorepair_app
  using (id in (select m.tenant_id from app.memberships m where m.user_id = app.current_user_id()));

-- Un utilisateur se voit lui-même et voit les membres du tenant courant.
create policy self_access on app.users to autorepair_app
  using (id = app.current_user_id())
  with check (id = app.current_user_id());
create policy tenant_members_read on app.users for select to autorepair_app
  using (id in (select m.user_id from app.memberships m where m.tenant_id = app.current_tenant_id()));

create policy tenant_isolation on app.roles to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());
create policy own_role_read on app.roles for select to autorepair_app
  using (id in (select m.role_id from app.memberships m where m.user_id = app.current_user_id()));

create policy tenant_isolation on app.memberships to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());
create policy self_read on app.memberships for select to autorepair_app
  using (user_id = app.current_user_id());

create policy tenant_isolation on app.invitations to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update, delete
  on app.tenants, app.users, app.roles, app.memberships, app.invitations
  to autorepair_app;

-- Acceptation d'une invitation --------------------------------------------------------------
-- L'invité n'est pas encore membre : la fonction lit l'invitation hors RLS, vérifie
-- qu'elle est valide et destinée à l'utilisateur courant, puis crée l'adhésion.

create function app.accept_invitation(p_token_hash bytea) returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_user_id uuid := app.current_user_id();
  v_invitation app.invitations;
begin
  if v_user_id is null then
    raise exception 'contexte utilisateur requis' using errcode = '42501';
  end if;

  select i.* into v_invitation
  from app.invitations i
  join app.users u on u.id = v_user_id and u.email = i.email
  where i.token_hash = p_token_hash
    and i.accepted_at is null
    and i.expires_at > now()
  for update of i;

  if not found then
    raise exception 'invitation invalide ou expirée' using errcode = 'P0002';
  end if;

  insert into app.memberships (tenant_id, user_id, role_id)
  values (v_invitation.tenant_id, v_user_id, v_invitation.role_id)
  on conflict (tenant_id, user_id) do update set role_id = excluded.role_id;

  update app.invitations set accepted_at = now() where id = v_invitation.id;

  return v_invitation.tenant_id;
end
$$;

revoke all on function app.accept_invitation(bytea) from public;
grant execute on function app.accept_invitation(bytea) to autorepair_app;
