-- Pourquoi un correctif soumis n'a pas de Pull Request : retenu par la politique du tenant,
-- préparé depuis un dossier local (aucune révision GitHub), ou pas de connexion GitHub.
alter table app.fixes
  add column pr_skipped_reason text
    check (pr_skipped_reason in ('held_by_policy', 'local_repository', 'no_git_connection'));
