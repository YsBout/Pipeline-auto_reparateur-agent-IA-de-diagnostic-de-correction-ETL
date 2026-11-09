-- Arrêt de l'agent (aucun correctif trouvé, dépôt introuvable, pause…) ou panne passagère
-- (exception, que l'agent retente seul) : l'interface ne donne pas la même consigne.

alter table app.incidents
  add column agent_error_final boolean not null default false;
