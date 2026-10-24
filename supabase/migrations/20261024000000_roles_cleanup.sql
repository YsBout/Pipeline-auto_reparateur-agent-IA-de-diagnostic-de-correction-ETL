-- La facturation est hors périmètre : la permission `billing:manage` disparaît des rôles
-- existants (les rôles se valident contre la liste des permissions connues).
update app.roles
set permissions = array_remove(permissions, 'billing:manage')
where 'billing:manage' = any(permissions);
