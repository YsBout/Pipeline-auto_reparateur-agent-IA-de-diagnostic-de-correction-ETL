-- Réutilisation d'un correctif validé pour une panne semblable (F-29) : similarité minimale
-- avec le souvenir, réglable par le tenant ; null désactive la réutilisation.

alter table app.tenant_policies
  add column reuse_min_similarity numeric(4, 3) default 0.9
    check (reuse_min_similarity between 0.5 and 1);
