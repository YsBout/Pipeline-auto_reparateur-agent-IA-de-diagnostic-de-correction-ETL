-- Connexion GitLab (F-06) par jeton d'accès de projet ou de groupe : son compte robot n'a de
-- droits que sur ce projet ou ce groupe. Le jeton reste au coffre du tenant ; le webhook
-- GitLab s'authentifie par un secret propre au tenant, dont seule l'empreinte est gardée.

alter table app.git_connections drop constraint git_connections_provider_check;
alter table app.git_connections
  add constraint git_connections_provider_check check (provider in ('github', 'gitlab')),
  alter column installation_id drop not null,
  add column base_url text check (base_url ~ '^https://[^/?#]+$'),
  add column secret_name text,
  add column webhook_token_hash bytea unique,
  add constraint git_connections_shape check (
    case provider
      when 'github' then installation_id is not null
      when 'gitlab' then base_url is not null and secret_name is not null
                         and webhook_token_hash is not null
    end
  );

-- Hébergeur du dépôt de chaque pipeline : GitHub par défaut, comme avant.
alter table app.pipelines
  add column git_provider text not null default 'github'
    check (git_provider in ('github', 'gitlab'));

-- Webhook GitLab : tenant désigné par l'empreinte du secret reçu, sans rien d'autre.
create function app.gitlab_tenant_for_token(p_hash bytea) returns uuid
language sql
security definer
set search_path = ''
as $$
  select tenant_id from app.git_connections
  where provider = 'gitlab' and webhook_token_hash = p_hash
$$;

revoke all on function app.gitlab_tenant_for_token(bytea) from public;
grant execute on function app.gitlab_tenant_for_token(bytea) to autorepair_app;

-- Décision prise dans GitLab (fusion ou fermeture de la Merge Request).
alter table app.validations drop constraint validations_channel_check;
alter table app.validations
  add constraint validations_channel_check check (channel in ('web', 'github', 'gitlab', 'email'));
