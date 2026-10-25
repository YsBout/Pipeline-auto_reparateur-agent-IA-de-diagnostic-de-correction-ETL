-- Budgets de l'agent par incident (chapitre 4) et rappels de validation (workflow Inngest).

-- Plafond de jetons LLM par incident (null : pas de plafond), durée maximale de travail de
-- l'agent sur un incident, délai entre deux rappels d'un correctif soumis (null : aucun rappel).
alter table app.tenant_policies
  add column incident_token_budget integer default 200000
    check (incident_token_budget between 1000 and 10000000),
  add column incident_max_minutes integer not null default 30
    check (incident_max_minutes between 1 and 1440),
  add column validation_reminder_hours integer default 24
    check (validation_reminder_hours between 1 and 168);

-- Début du travail de l'agent (mesure de la durée), et escalade vers un humain : quand et pourquoi.
alter table app.incidents
  add column agent_started_at timestamptz,
  add column escalated_at timestamptz,
  add column escalation_reason text
    check (escalation_reason in ('attempts', 'tokens', 'duration'));

-- Jetons consommés par incident, relus avant chaque appel au modèle.
create index llm_calls_incident_idx on app.llm_calls (incident_id) where incident_id is not null;
