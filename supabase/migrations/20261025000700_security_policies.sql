-- Sécurité des comptes (F-02) : le tenant peut exiger la double authentification (TOTP) et la
-- connexion par SSO (SAML ou OIDC) de ses membres. L'API vérifie le niveau d'assurance et la
-- méthode de connexion portés par le jeton Supabase Auth.
alter table app.tenant_policies
  add column require_mfa boolean not null default false,
  add column require_sso boolean not null default false;

-- Exigences des tenants dont l'utilisateur courant est membre : lues avec ses adhésions, hors
-- contexte de tenant (la politique d'isolation ne montre que le tenant courant).
create function app.my_tenant_security()
returns table (tenant_id uuid, require_mfa boolean, require_sso boolean)
language sql
stable
security definer
set search_path = ''
as $$
  select m.tenant_id, coalesce(p.require_mfa, false), coalesce(p.require_sso, false)
  from app.memberships m
  left join app.tenant_policies p on p.tenant_id = m.tenant_id
  where m.user_id = app.current_user_id()
$$;

revoke all on function app.my_tenant_security() from public;
grant execute on function app.my_tenant_security() to autorepair_app;
