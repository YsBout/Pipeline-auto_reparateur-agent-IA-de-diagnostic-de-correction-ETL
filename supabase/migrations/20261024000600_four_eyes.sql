-- Double validation et politique « quatre yeux » (F-24, chapitre 2).
-- Un correctif dont le risque atteint `dual_approval_risk` exige deux validateurs distincts ;
-- avec `four_eyes`, la personne qui a déclenché l'incident ne peut pas l'approuver.

alter table app.tenant_policies
  add column four_eyes boolean not null default false,
  -- Niveau de risque à partir duquel deux approbations sont exigées ; null : jamais.
  add column dual_approval_risk text default 'high'
    check (dual_approval_risk in ('low', 'medium', 'high'));

-- Approbations individuelles d'un correctif. La décision finale reste unique
-- (`app.validations`) : elle est prise quand le nombre d'approbations requis est atteint.
create table app.fix_approvals (
  tenant_id uuid not null references app.tenants (id) on delete cascade,
  fix_id uuid not null,
  actor_id uuid not null references app.users (id) on delete cascade,
  channel text not null check (channel in ('web', 'email')),
  created_at timestamptz not null default now(),
  primary key (tenant_id, fix_id, actor_id),
  foreign key (tenant_id, fix_id) references app.fixes (tenant_id, id) on delete cascade
);

alter table app.fix_approvals enable row level security;

create policy tenant_isolation on app.fix_approvals to autorepair_app
  using (tenant_id = app.current_tenant_id())
  with check (tenant_id = app.current_tenant_id());

grant select, insert on app.fix_approvals to autorepair_app;
