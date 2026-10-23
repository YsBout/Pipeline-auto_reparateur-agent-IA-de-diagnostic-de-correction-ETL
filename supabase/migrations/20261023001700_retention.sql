-- Conservation des données (chapitre 7) : purge planifiée, tous tenants confondus.
-- Les prompts et réponses LLM disparaissent après 30 jours (les métriques restent), les
-- exécutions après 90 jours, les échantillons après 30 jours au plus. Le journal d'audit et
-- les validations (5 ans) ne sont jamais touchés ici.

create function app.purge_expired()
returns table (item text, removed bigint)
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_count bigint;
begin
  update app.llm_calls set prompt = null, response = null
  where created_at < now() - interval '30 days' and (prompt is not null or response is not null);
  get diagnostics v_count = row_count;
  item := 'llm_prompts'; removed := v_count; return next;

  delete from app.run_samples where created_at < now() - interval '30 days';
  get diagnostics v_count = row_count;
  item := 'run_samples'; removed := v_count; return next;

  delete from app.runs where received_at < now() - interval '90 days';
  get diagnostics v_count = row_count;
  item := 'runs'; removed := v_count; return next;
end
$$;

revoke all on function app.purge_expired() from public;
grant execute on function app.purge_expired() to autorepair_app;
