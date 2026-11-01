-- Suppression d'un incident depuis l'interface (administrateur) : diagnostics, correctifs,
-- rapports de test et décisions suivent par cascade ; les runs et la mémoire d'incidents
-- restent (référence remise à null). Le journal d'audit garde la trace, décisions comprises.
grant delete on app.incidents to autorepair_app;
