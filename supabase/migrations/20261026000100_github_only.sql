-- GitHub seul hébergeur Git (F-06) : GitLab et Bitbucket sont retirés du produit. Les
-- connexions existantes et leurs secrets sont supprimés, les pipelines repassent sur GitHub.
-- L'historique des décisions prises chez ces hébergeurs (app.validations) est conservé.

delete from app.secrets where name in ('git.gitlab', 'git.bitbucket', 'git.bitbucket.webhook');
delete from app.git_connections where provider <> 'github';
update app.pipelines set git_provider = 'github' where git_provider <> 'github';

drop function app.gitlab_tenant_for_token(bytea);

alter table app.git_connections drop constraint git_connections_shape;
alter table app.git_connections drop constraint git_connections_provider_check;
alter table app.git_connections
  drop column base_url,
  drop column secret_name,
  drop column webhook_token_hash,
  alter column installation_id set not null,
  add constraint git_connections_provider_check check (provider = 'github');

alter table app.pipelines drop constraint pipelines_git_provider_check;
alter table app.pipelines
  add constraint pipelines_git_provider_check check (git_provider = 'github');
