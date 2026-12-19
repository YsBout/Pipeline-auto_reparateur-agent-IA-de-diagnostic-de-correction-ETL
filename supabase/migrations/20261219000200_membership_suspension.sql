-- Suspension d'un membre : il garde son rôle mais n'accède plus au tenant tant qu'il n'est pas
-- réactivé. Un administrateur suspend un membre (Administration › Équipe) ; un utilisateur peut
-- désactiver son propre compte (Sécurité du compte), ce qui suspend toutes ses adhésions.
-- `disabled_by` garde l'auteur : l'utilisateur lui-même ou un administrateur.
alter table app.memberships
  add column disabled_at timestamptz,
  add column disabled_by uuid references app.users (id) on delete set null;
