-- Système multi-agent (docs/SYSTEME_MULTI_AGENT.md), étape 1 : fondations.
-- * Deux nouvelles tâches LLM pour les agents spécialisés : la relecture des correctifs
--   (`review`) et l'analyse de l'échantillon de données (`data_analysis`).
-- * Les agents spécialisés actifs du tenant. Vide par défaut : aucun agent spécialisé, l'agent
--   se comporte exactement comme avant.
-- Les affectations et politiques existantes restent valides.

alter table app.llm_assignments drop constraint llm_assignments_task_check;
alter table app.llm_assignments
  add constraint llm_assignments_task_check
    check (task in (
      'qualification', 'fix_generation', 'explanation', 'embeddings', 'review', 'data_analysis'
    ));

alter table app.tenant_policies
  add column specialist_agents text[] not null default '{}'
    check (specialist_agents <@ array['reviewer', 'data_analyst', 'category_fixers']::text[]);
