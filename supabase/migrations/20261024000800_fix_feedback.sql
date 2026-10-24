-- Retour humain sur un correctif décidé (F-30) : bon ou mauvais, avec un commentaire. Il
-- réordonne la mémoire d'incidents (un souvenir jugé mauvais n'est plus proposé) et ajuste
-- la confiance des règles du catalogue souvent désavouées dans le tenant.

create table app.fix_feedback (
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  fix_id uuid not null,
  actor_id uuid not null references app.users (id) on delete cascade,
  verdict text not null check (verdict in ('good', 'bad')),
  comment text check (char_length(comment) <= 2000),
  created_at timestamptz not null default now(),
  -- Un avis par personne et par correctif ; le donner à nouveau le remplace.
  primary key (tenant_id, fix_id, actor_id),
  foreign key (tenant_id, fix_id) references app.fixes (tenant_id, id) on delete cascade
);

alter table app.fix_feedback enable row level security;

create policy tenant_isolation on app.fix_feedback to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert, update on app.fix_feedback to autorepair_app;
