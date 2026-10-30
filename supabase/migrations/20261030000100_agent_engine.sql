-- Moteur de l'agent choisi par le tenant (chapitre 4) :
-- * state_graph (défaut) : graphe d'états, règles et catalogue d'abord, LLM pour l'inconnu ;
-- * llm : le modèle qualifie et propose d'abord, règles, catalogue et mémoire en repli.
-- Les étapes, la sandbox, les budgets et la validation humaine restent les mêmes.

alter table app.tenant_policies
  add column agent_engine text not null default 'state_graph'
    check (agent_engine in ('state_graph', 'llm'));
