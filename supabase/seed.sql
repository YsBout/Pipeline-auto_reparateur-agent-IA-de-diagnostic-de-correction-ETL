-- Données de développement (chapitre 10 : jamais de données clients).
-- Rejouées par `pnpm supabase db reset`.

-- Développement seulement : le rôle applicatif peut se connecter avec un mot de passe connu.
-- En préproduction et en production, le mot de passe est fixé hors du dépôt.
alter role autorepair_app login password 'autorepair_app';
