-- Journal d'audit immuable (chapitre 7, F-33).
-- Ajout seul : chaque événement porte l'empreinte du précédent, par tenant.
-- Toute modification ou suppression est refusée ; une altération directe en base est
-- détectée par app.verify_audit_chain().

create table app.audit_events (
  id bigint generated always as identity primary key,
  tenant_id uuid not null references app.tenants (id),
  seq bigint not null,
  actor_type text not null check (actor_type in ('user', 'service_account', 'system')),
  actor_id uuid,
  action text not null check (action ~ '^[a-z_]+(\.[a-z_]+)+$'),
  object_type text not null,
  object_id text,
  data jsonb not null default '{}',
  created_at timestamptz not null,
  prev_hash bytea,
  hash bytea not null,
  unique (tenant_id, seq)
);

-- Sérialisation canonique : un tableau JSON, sans ambiguïté de séparateur.
create function app.audit_event_hash(
  p_prev_hash bytea,
  p_tenant_id uuid,
  p_seq bigint,
  p_actor_type text,
  p_actor_id uuid,
  p_action text,
  p_object_type text,
  p_object_id text,
  p_data jsonb,
  p_created_at timestamptz
) returns bytea
language sql immutable
set search_path = ''
as $$
  select extensions.digest(
    coalesce(p_prev_hash, ''::bytea) || convert_to(
      jsonb_build_array(
        p_tenant_id, p_seq, p_actor_type, p_actor_id, p_action, p_object_type, p_object_id,
        p_data, to_char(p_created_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')
      )::text,
      'UTF8'
    ),
    'sha256'
  )
$$;

create function app.audit_events_chain() returns trigger
language plpgsql
as $$
declare
  v_last app.audit_events;
begin
  -- Sérialise les insertions d'un même tenant pour garder une chaîne linéaire.
  perform pg_advisory_xact_lock(hashtextextended('audit:' || new.tenant_id::text, 0));

  select * into v_last
  from app.audit_events
  where tenant_id = new.tenant_id
  order by seq desc
  limit 1;

  new.seq := coalesce(v_last.seq, 0) + 1;
  new.prev_hash := v_last.hash;
  new.created_at := clock_timestamp();
  new.hash := app.audit_event_hash(
    new.prev_hash, new.tenant_id, new.seq, new.actor_type, new.actor_id, new.action,
    new.object_type, new.object_id, new.data, new.created_at
  );
  return new;
end
$$;

create trigger audit_events_chain
  before insert on app.audit_events
  for each row execute function app.audit_events_chain();

create function app.audit_events_immutable() returns trigger
language plpgsql
as $$
begin
  raise exception 'le journal d''audit est en ajout seul' using errcode = '42501';
end
$$;

create trigger audit_events_immutable
  before update or delete on app.audit_events
  for each row execute function app.audit_events_immutable();

create trigger audit_events_no_truncate
  before truncate on app.audit_events
  for each statement execute function app.audit_events_immutable();

-- Renvoie le premier numéro de séquence dont l'empreinte ne correspond pas, ou null.
create function app.verify_audit_chain(p_tenant_id uuid) returns bigint
language sql stable
as $$
  with chain as (
    select
      e.seq,
      e.hash,
      e.prev_hash,
      lag(e.hash) over (order by e.seq) as expected_prev,
      lag(e.seq) over (order by e.seq) as previous_seq,
      app.audit_event_hash(
        e.prev_hash, e.tenant_id, e.seq, e.actor_type, e.actor_id, e.action,
        e.object_type, e.object_id, e.data, e.created_at
      ) as recomputed
    from app.audit_events e
    where e.tenant_id = p_tenant_id
  )
  select min(seq)
  from chain
  where hash <> recomputed
     or prev_hash is distinct from expected_prev
     or seq <> coalesce(previous_seq, 0) + 1
$$;

alter table app.audit_events enable row level security;

create policy tenant_isolation on app.audit_events to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert on app.audit_events to autorepair_app;
