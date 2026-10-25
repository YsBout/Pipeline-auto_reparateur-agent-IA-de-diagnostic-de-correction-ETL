-- Connexion Bitbucket Cloud (F-06) par jeton d'accès de dépôt, de projet ou d'espace de travail :
-- son compte robot n'a de droits que sur ce périmètre. Le jeton et le secret de signature des
-- webhooks restent au coffre du tenant ; Bitbucket signe chaque webhook (HMAC-SHA256).

alter table app.git_connections drop constraint git_connections_provider_check;
alter table app.git_connections drop constraint git_connections_shape;
alter table app.git_connections
  add constraint git_connections_provider_check
    check (provider in ('github', 'gitlab', 'bitbucket')),
  add constraint git_connections_shape check (
    case provider
      when 'github' then installation_id is not null
      when 'gitlab' then base_url is not null and secret_name is not null
                         and webhook_token_hash is not null
      when 'bitbucket' then secret_name is not null
    end
  );

alter table app.pipelines drop constraint pipelines_git_provider_check;
alter table app.pipelines
  add constraint pipelines_git_provider_check
    check (git_provider in ('github', 'gitlab', 'bitbucket'));

-- Décision prise dans Bitbucket (fusion ou refus de la Pull Request).
alter table app.validations drop constraint validations_channel_check;
alter table app.validations
  add constraint validations_channel_check
    check (channel in ('web', 'github', 'gitlab', 'bitbucket', 'email'));
