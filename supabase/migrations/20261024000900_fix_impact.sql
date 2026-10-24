-- Rayon d'impact en aval (F-17) : modèles qui dépendent des modèles modifiés et exposures
-- dbt (tableaux de bord, applications), calculés quand le dépôt est lu à l'étape 4.

alter table app.fixes add column impact jsonb;
