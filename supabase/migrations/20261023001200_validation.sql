-- Validation humaine et application des correctifs (chapitre 4, F-23, F-25).

-- État « en vérification » : correctif fusionné, en attente d'un run réussi du pipeline.
alter table app.incidents drop constraint incidents_status_check;
alter table app.incidents add constraint incidents_status_check check (
  status in ('open', 'diagnosed', 'awaiting_validation', 'verifying', 'resolved', 'rejected')
);
drop index app.incidents_open_signature_idx;
create unique index incidents_open_signature_idx
  on app.incidents (tenant_id, pipeline_id, detection_signature)
  where status in ('open', 'diagnosed', 'awaiting_validation', 'verifying');

alter table app.fixes
  add column revert_pr_number integer,
  add column revert_pr_url text;

-- Décisions humaines : qui, quand, quoi, par quel canal, avec quel commentaire (5 ans).
create table app.validations (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  fix_id uuid not null,
  decision text not null check (decision in ('approved', 'rejected')),
  channel text not null check (channel in ('web', 'github', 'email')),
  actor_id uuid references app.users (id) on delete set null,
  actor_login text,
  comment text,
  pr_url text,
  created_at timestamptz not null default now(),
  -- Une seule décision par correctif : le webhook GitHub qui suit une décision prise dans
  -- l'interface ne la double pas.
  unique (tenant_id, fix_id),
  check (decision = 'approved' or length(trim(coalesce(comment, ''))) > 0),
  foreign key (tenant_id, fix_id) references app.fixes (tenant_id, id) on delete cascade
);

alter table app.validations enable row level security;

create policy tenant_isolation on app.validations to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert on app.validations to autorepair_app;

-- Webhook GitHub : retrouve le correctif d'une Pull Request. Le webhook n'appartient à aucun
-- tenant : la fonction ne renvoie que les identifiants, et seulement si l'installation, le
-- dépôt, le numéro et la branche concordent.
create function app.fix_for_pull_request(
  p_installation_id bigint, p_repository text, p_pr_number integer, p_branch text
)
returns table (tenant_id uuid, fix_id uuid, kind text)
language sql
security definer
set search_path = ''
as $$
  select f.tenant_id, f.id,
         case when f.pr_number = p_pr_number then 'fix' else 'revert' end
  from app.fixes f
  join app.incidents i on i.tenant_id = f.tenant_id and i.id = f.incident_id
  join app.pipelines p on p.tenant_id = i.tenant_id and p.id = i.pipeline_id
  join app.git_connections g on g.tenant_id = f.tenant_id and g.provider = 'github'
  where g.installation_id = p_installation_id
    and lower(p.repository) = lower(p_repository)
    and (
      (f.pr_number = p_pr_number and f.branch = p_branch)
      or f.revert_pr_number = p_pr_number
    )
$$;

revoke all on function app.fix_for_pull_request(bigint, text, integer, text) from public;
grant execute on function app.fix_for_pull_request(bigint, text, integer, text) to autorepair_app;

-- Désinstallation de l'application GitHub : la connexion disparaît pour tous les tenants.
create function app.forget_github_installation(p_installation_id bigint) returns integer
language sql
security definer
set search_path = ''
as $$
  with removed as (
    delete from app.git_connections
    where provider = 'github' and installation_id = p_installation_id
    returning 1
  )
  select count(*)::integer from removed
$$;

revoke all on function app.forget_github_installation(bigint) from public;
grant execute on function app.forget_github_installation(bigint) to autorepair_app;
