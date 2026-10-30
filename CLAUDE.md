# Consignes pour les assistants de code

- Spécification : `Cahier des charges — Pipeline auto-réparateur (SaaS).md`. Synthèse : `CONTEXTE.md`. Suivi : `AVANCEMENT.md`, à mettre à jour à chaque changement livré.
- Langue : documentation, commentaires et messages de commit en français.
- Commandes : `make setup`, `make check` (doit passer avant tout commit), `make gen-api` après un changement d'API.
- L'utilisateur travaille sous Windows, sans `make` : dans la documentation et les messages qui lui sont destinés, donner uniquement les commandes Windows (`install.cmd`, `dev.cmd`, `scripts\autorepair.ps1 …`), jamais de commande `make`. Le Makefile reste réservé à la CI et aux assistants.

## Commits et Pull Requests

- Ne jamais écrire l'identifiant ni le lien d'une session Claude (pas de ligne `Claude-Session:` ni d'URL `claude.ai/code/session_…`) dans un message de commit, un titre ou une description de Pull Request.

## Base de données

- Toute table métier vit dans le schéma `app`, porte un `tenant_id`, active la Row-Level Security et reçoit une politique fondée sur `app.current_tenant_id()`. Le test `test_every_table_is_tenant_isolated` le vérifie.
- L'API et les workers se connectent avec le rôle `autorepair_app` (sans `BYPASSRLS`) et fixent le contexte par transaction via `Database.tenant()` ou `Database.user()`.
- Une migration publiée ne se modifie plus : on en ajoute une nouvelle.
