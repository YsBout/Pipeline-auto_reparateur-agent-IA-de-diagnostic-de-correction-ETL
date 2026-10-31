-- Pause de l'agent sur un seul incident, depuis sa page : l'agent ne fait plus rien sur cet
-- incident jusqu'à la reprise (relance), sans toucher aux autres incidents du pipeline.
alter table app.incidents add column agent_paused_at timestamptz;

-- Un seul validateur suffit par défaut ; la double validation reste réglable par le tenant.
alter table app.tenant_policies alter column dual_approval_risk set default null;
