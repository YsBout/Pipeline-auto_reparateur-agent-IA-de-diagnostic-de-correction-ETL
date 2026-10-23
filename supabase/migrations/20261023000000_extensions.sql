-- Extensions nécessaires dès le départ, dans le schéma `extensions` (convention Supabase).
create schema if not exists extensions;

-- pgcrypto : empreintes du journal d'audit (chapitre 7).
create extension if not exists pgcrypto with schema extensions;

-- pgvector : mémoire d'incidents par tenant (F-28, chapitre 7).
create extension if not exists vector with schema extensions;
