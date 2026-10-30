-- Panne de l'agent pendant la réparation d'un incident : l'étape en cause, le message
-- (masqué : ni secret ni donnée personnelle) et sa date. Affichée sur la page de l'incident et
-- dans la file de validation ; effacée dès que l'étape réussit.

alter table app.incidents
  add column agent_error text check (char_length(agent_error) <= 2000),
  add column agent_error_step text check (char_length(agent_error_step) <= 100),
  add column agent_error_at timestamptz;
