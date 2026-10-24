-- Vecteurs de la mémoire d'incidents calculés en tâche de fond (F-28). Seuls les tenants qui
-- ont affecté un profil à la tâche « embeddings » et ont des souvenirs sont parcourus ; la
-- fonction ne renvoie que des identifiants, le calcul se fait ensuite sous la RLS du tenant.

create function app.tenants_with_embeddings(p_limit integer)
returns table (tenant_id uuid)
language sql
security definer
set search_path = ''
as $$
  select distinct a.tenant_id
  from app.llm_assignments a
  where a.task = 'embeddings'
    and exists (select 1 from app.incident_memories m where m.tenant_id = a.tenant_id)
  limit p_limit
$$;

revoke all on function app.tenants_with_embeddings(integer) from public;
grant execute on function app.tenants_with_embeddings(integer) to autorepair_app;
