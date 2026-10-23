-- Extensions nécessaires dès le départ.
-- pgvector : mémoire d'incidents par tenant (F-28, chapitre 7).
create extension if not exists vector with schema extensions;
