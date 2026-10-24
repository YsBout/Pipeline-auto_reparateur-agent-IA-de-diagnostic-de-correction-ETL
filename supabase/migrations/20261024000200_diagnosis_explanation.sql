-- Explication du diagnostic par le LLM (F-13). La cause et la confiance restent celles des
-- règles ; l'explication les reformule pour un lecteur non spécialiste, à partir des seules
-- preuves transmises au modèle. Absente si aucun profil n'est affecté à la tâche.

alter table app.diagnoses
  add column explanation text check (char_length(explanation) <= 2000);
