-- Connecteurs Prefect, Dagster et dbt Cloud (F-04), scrutés comme Airflow. dbt Core, sans API,
-- passe par le webhook générique.
alter table app.connectors drop constraint connectors_kind_check;
alter table app.connectors
  add constraint connectors_kind_check
    check (kind in ('airflow', 'prefect', 'dagster', 'dbt_cloud', 'postgres', 's3'));
