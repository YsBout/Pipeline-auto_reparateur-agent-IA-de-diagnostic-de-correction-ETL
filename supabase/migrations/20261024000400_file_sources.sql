-- Source de fichiers en lecture seule sur stockage objet compatible S3 (F-07). Comme la source
-- PostgreSQL, elle se rattache à un pipeline par `source_connector_id` ; la clé secrète
-- d'accès reste au coffre du tenant.

alter table app.connectors drop constraint connectors_kind_check;
alter table app.connectors
  add constraint connectors_kind_check check (kind in ('airflow', 'postgres', 's3'));
