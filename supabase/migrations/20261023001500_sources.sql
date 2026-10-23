-- Source de données en lecture seule d'un pipeline (F-07) : l'agent y lit un échantillon.
alter table app.pipelines
  add column source_connector_id uuid,
  add constraint pipelines_source_connector_fk foreign key (tenant_id, source_connector_id)
    references app.connectors (tenant_id, id) on delete set null (source_connector_id);
