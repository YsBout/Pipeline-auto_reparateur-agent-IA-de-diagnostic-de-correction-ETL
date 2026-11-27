# Avancement du projet — Pipeline auto-réparateur (SaaS)

> Suivi de l'avancement par rapport au [cahier des charges](./Cahier%20des%20charges%20—%20Pipeline%20auto-réparateur%20(SaaS).md). Contexte résumé : [CONTEXTE.md](./CONTEXTE.md).
> Mettre à jour ce fichier à chaque Pull Request fusionnée.

**Dernière mise à jour :** 19/11/2026
**Phase en cours :** périmètre de la version 1 figé au niveau livré (cahier des charges, version 1.1, chapitre 15) ; reste l'exploitation : clé E2B, AWS KMS, hébergement, recette
**État global :** toutes les exigences au périmètre sont livrées, sauf la sandbox E2B (F-18), essayée seulement en local. Essai réel GitHub validé sur le dépôt `pipeline-etl` (Airflow, PostgreSQL, dbt) : six Pull Requests ouvertes par l'App puis fusionnées depuis la file de validation. Banc d'injection de pannes : 81,7 % de réparations, 0 % de fausses corrections.

Légende : ⬜ à faire · 🟨 en cours · ✅ terminé · ⏸️ reporté · ❌ abandonné

---

## 1. Synthèse

| Indicateur | Valeur |
| --- | --- |
| Exigences MVP terminées | 27 / 28 (F-18 : essai E2B réel à faire) |
| Exigences « Ensuite » terminées | 7 / 7 |
| Exigences « Plus tard » terminées | 2 / 2 |
| Exigences ajoutées en cours de route (F-39 à F-44) | 6 / 6 |
| Barrières de qualité franchies | 1 / 4 (isolation) ; banc atteint, essais réels à faire |
| Clients pilotes | 0 / 3 à 5 |

## 2. Feuille de route

> Le schéma de la feuille de route (chapitre 13) n'est pas lisible dans le Markdown. Le découpage ci-dessous est **reconstitué** à partir des barrières citées dans le document (isolation ch. 8, banc ch. 12, go/no-go ch. 12, objectifs de service ch. 9) — à confirmer.

| Phase | Contenu | Barrière de sortie | État |
| --- | --- | --- | --- |
| 0. Cadrage | Cahier des charges, choix d'outils, environnement de développement | — | ✅ |
| 1. Fondations | Monodépôt, CI, Supabase + RLS, comptes/tenants, secrets, audit | Tests d'isolation entre tenants verts et bloquants (ch. 8) | ✅ |
| 2. Tranche verticale de l'agent | Webhook/Airflow → qualification → catalogue → sandbox → PR GitHub | Cibles du banc d'injection de pannes atteintes (ch. 12) | 🟨 |
| 3. MVP complet + bêta fermée | Validation, notifications, tableau de bord, LLM BYOK, admin | Go / no-go de la recette (ch. 12) | ⬜ |
| 4. Ouverture commerciale | Exploitation, page d'état, test d'intrusion, support | Objectifs de service tenus (ch. 9) | ⬜ |
| 5. Extensions | Exigences « Ensuite » et « Plus tard » selon demandes clients | — | ⬜ |

## 3. Exigences fonctionnelles — MVP

| ID | Module | Exigence | État | PR / notes |
| --- | --- | --- | --- | --- |
| F-01 | Comptes | Inscription, tenant, invitations, rôles (identité managée) | ✅ | API `/v1` et interface : connexion, création du premier tenant, membres (rôle, retrait), invitation envoyée par e-mail (Resend) avec son lien, ou lien à transmettre si l'e-mail n'est pas configuré (jeton dans le fragment de l'URL, conservé le temps de la connexion). rôles personnalisés (jamais plus que les permissions de leur auteur, ni celles du seul propriétaire ; rôles intégrés immuables ; rôle attribué non supprimable) |
| F-03 | Connecteurs | Airflow : DAG runs, tâches, logs via API REST | ✅ | API v1 (Airflow 2) et v2 (Airflow 3), basic ou bearer ; scrutation toutes les 2 min, idempotente ; sonde de santé ; relance après correctif |
| F-05 | Connecteurs | Webhook générique d'échec | ✅ | `POST /v1/events/runs`, clé d'API `events:ingest`, idempotent par run |
| F-06 | Connecteurs | Connexion GitHub par application installée | ✅ | App GitHub : installation vérifiée par OAuth, `state` signé, jeton limité au dépôt du pipeline (casse du nom tolérée), lecture par archive ; création de l'App en un clic par manifeste ; dépôts connectés affichés, déconnexion. GitLab et Bitbucket retirés. Essai réel validé sur `KIRaDV777/Pipeline-ETL` : Pull Requests ouvertes par l'App puis fusionnées depuis la file de validation |
| F-07 | Connecteurs | Sources en lecture seule : PostgreSQL et fichiers | ✅ | PostgreSQL : lecture seule imposée, délai et lignes plafonnés, tables vérifiées ; l'agent lit les tables du modèle si aucun échantillon n'est reçu. Fichiers : octets bruts reçus par le webhook (`files`, 5 fichiers de 1 Mo au plus, supprimés à la clôture), ou lus dans un stockage compatible S3 rattaché au pipeline : fichiers cités par l'échec (URL `s3://` ou nom de fichier de données dans la trace et les logs), sous le préfixe configuré uniquement, GET seuls, premier mégaoctet lu en flux même si le serveur ignore `Range`, sonde de santé par listage. SFTP non traité (à confirmer selon les clients pilotes) |
| F-08 | Détection | Réception temps réel des échecs + dédoublonnage | ✅ | Un incident ouvert par pipeline et signature normalisée ; compteur d'occurrences |
| F-09 | Détection | Extraction erreur, trace, tâche, jeu de données | ✅ | Traces Python, PostgreSQL, dbt, préfixes Airflow ; logs bornés à 512 000 caractères |
| F-11 | Diagnostic | Classification dans la taxonomie | ✅ | Règles déterministes ; repli LLM contraint à la taxonomie pour les cas inconnus |
| F-12 | Diagnostic | Échantillonnage + masquage avant envoi LLM | ✅ | Jetons stables (e-mail, IBAN, carte, NIR, téléphone, IP), colonnes sensibles, secrets retirés à tous les niveaux ; trois niveaux d'envoi |
| F-13 | Diagnostic | Cause en langage clair + confiance + preuves | ✅ | Cause, confiance et preuves issues des règles ; explication rédigée par le LLM quand un profil est affecté à la tâche « explication » : diagnostic et erreur masqués seulement (pas l'échantillon), cause et confiance inchangées, explication écartée si elle cite un nom ou un nombre absent des données transmises ; affichée dans l'incident, la file de validation et la PR (texte rendu inerte : ni mention, ni HTML) |
| F-14 | Correctif | Catalogue de règles déterministes | ✅ | Renommage, format de date (abstention si ambigu), format de nombre, cast de type, dédoublonnage, quarantaine des nulls, encodage du fichier source (Windows-1252, UTF-16 ; abstention si fichier mélangé ou appel incertain), filtrage des valeurs aberrantes : limite du type lue dans l'erreur (`numeric(p, s)`, entiers), seule colonne de l'échantillon qui la dépasse (abstention sinon), lignes mises en quarantaine et limite revérifiée en sandbox |
| F-15 | Correctif | Génération LLM sous contrainte (diff structuré) | ✅ | Hors catalogue seulement ; réponse en schéma strict ; chemins contrôlés ; analyse statique ; sandbox ; 3 tentatives avec l'échec en contexte |
| F-16 | Correctif | Patch code, patch mapping/schéma, quarantaine de lignes | ✅ | Trois formes ; diff minimal sur le texte d'origine, Jinja dbt préservé |
| F-18 | Sandbox | Exécution sur échantillon, sandbox managée sans réseau | 🟨 | E2B retenu : micro-VM neuve, Internet coupé, image `sandbox/e2b.Dockerfile` ; exécuteur local en dev. correctifs Python d'encodage prouvés par décodage des fichiers reçus (le correctif ne doit changer que l'encodage déclaré). Reste : construire le modèle E2B et l'essayer avec une vraie clé ; autres correctifs Python |
| F-19 | Sandbox | Tests auto : passe, schéma conforme, pas de régression | ✅ | Reproduction, exécution, schéma de sortie, non-régression (si échantillon sain), lignes conservées (quarantaine), plus de nulls ni de doublons |
| F-20 | Sandbox | Rapport de preuve joint | ✅ | `app.test_reports` : contrôles, entrées, sorties, métriques, image ; `GET …/fixes/{id}/report` |
| F-21 | Validation | File de validation (diff, preuve, confiance, impact) | ✅ | `GET …/validations/pending` : correctifs soumis du plus ancien au plus récent, avec diagnostic, diff, contrôles de la sandbox, confiance, rayon d'impact (fichiers, niveau de risque) et lien de la PR ; filtres par pipeline et par risque, décompte par niveau, droit de décider (`fixes:approve`). écran `/validations` (filtre par risque, détail, approbation, rejet motivé) |
| F-22 | Validation | Branche + Pull Request automatiques | ✅ | Branche `autorepair/incident-…`, commit sur la révision analysée, PR avec diagnostic, preuve de test et risque |
| F-23 | Validation | Approbation/rejet via UI et e-mail (commentaire au rejet) | ✅ | Interface web, e-mail (lien vers l'écran de décision, décision après connexion, canal « email » tracé ; pas de lien qui déciderait seul, que les antivirus de messagerie ouvriraient), API (`…/approve`, `…/reject` avec commentaire obligatoire) et GitHub (fusion ou fermeture) ; une seule décision par correctif |
| F-25 | Validation | Fusion, relance, vérification, retour arrière auto | ✅ | Fusion, relance du DAG (Airflow), vérification par le run, PR de retour arrière si le même échec revient, mémoire alimentée, échantillons supprimés |
| F-26 | Autonomie | Niveaux 0 et 1 par pipeline | ✅ | Niveau 0 : diagnostic seul, aucun correctif proposé ; 2 et 3 refusés |
| F-27 | Autonomie | Arrêt d'urgence par tenant et par pipeline | ✅ | Deux interrupteurs, vérifiés par l'agent avant chaque étape |
| F-28 | Mémoire | Stockage des incidents résolus (pgvector, par tenant) | ✅ | Alimentée à chaque clôture (réparé, rejeté, échoué), résumé nettoyé sans données. Embeddings par le profil affecté à la tâche « embeddings » : vecteurs calculés en tâche de fond (`embed-memories`, toutes les 15 min), jamais pendant une décision ; texte préparé au niveau d'envoi du profil (métadonnées : erreur normalisée seule) ; réindexation quand le modèle change ; à l'étape 3, similarité cosinus limitée au même modèle et à 0,8 au moins, en plus des rapprochements déterministes |
| F-32 | Notifications | E-mail et Slack par gravité et pipeline | ✅ | Tirées du journal d'audit (aucun doublon, pas d'historique à la création) ; e-mail (Resend) et Slack (webhook au coffre) ; gravité, pipelines suivis, lien vers la PR ou l'incident |
| F-33 | Audit | Journal immuable chaîné, export CSV/JSON | ✅ | Ajout seul, chaîné, vérifiable ; export CSV/JSON avec empreintes (audit:export, authentification récente, export journalisé) ; copie horaire par lots vers un stockage S3 en Object Lock COMPLIANCE pour 5 ans (signature SigV4 vérifiée sur le vecteur officiel AWS), reprise de la chaîne vérifiée à chaque lot, registre des copies conservé même après effacement du tenant |
| F-34 | Tableau de bord | Incidents, taux de réparation, MTTR, fausses corrections, coût LLM | ✅ | `GET …/dashboard` : incidents par état, réparation, temps jusqu'à la validation et jusqu'à la résolution, fausses corrections (approuvées puis annulées), origines, escalades, coût LLM. écran d'accueil |
| F-35 | API | API REST versionnée, clés de service, webhooks sortants | ✅ | `/v1`, OpenAPI, client TypeScript ; comptes de service et clés à durée limitée ; webhooks sortants tirés du journal d'audit (signature HMAC, SSRF bloquée, délai croissant puis suspension après un jour d'échecs, historique des livraisons) ; limites de débit par utilisateur, par clé et par tenant (429 et `Retry-After`) |
| F-38 | Administration | Config LLM, politiques, rétention, export/suppression | ✅ | Configuration LLM ; politique du tenant (seuil de confiance et rayon d'impact au-delà desquels le correctif est retenu, colonnes sensibles masquées avant le LLM, conservation des échantillons, durées raccourcies) ; export complet en JSON par lignes sans secrets (propriétaire, authentification récente) ; suppression programmée à 7 jours, annulable, qui efface tout sauf le journal d'audit et détruit les clés du tenant |

## 4. Exigences fonctionnelles — Ensuite / Plus tard

| ID | Exigence | Vague | État |
| --- | --- | --- | --- |
| F-02 | SSO SAML/OIDC, 2FA, SCIM | Ensuite | ✅ Double authentification TOTP (Supabase Auth) : activation par QR code, code demandé à chaque connexion, lien magique et SSO compris ; SSO SAML (domaine de l'entreprise) et OIDC (fournisseurs listés) ; politique du tenant « exiger la double authentification / le SSO » vérifiée par l'API sur le jeton (`aal2`, `amr`), activable seulement connecté ainsi. SCIM 2.0 (ressource User : liste filtrée, création, lecture, PUT, PATCH à la façon d'Entra ID et d'Okta, suppression) par jeton propre au tenant ; adhésion créée dès la première connexion, retirée à la désactivation, jamais pour un propriétaire |
| F-04 | Connecteurs Prefect, Dagster, dbt | Ensuite | ✅ Prefect (API REST 2/3), Dagster (GraphQL, OSS ou Dagster+), dbt Cloud (API v2) : scrutation des runs terminés avec l'étape et les logs de l'échec, sonde de santé, relance après correctif ; dbt Core par le webhook générique. Interface commune aux orchestrateurs, Airflow compris |
| F-17 | Estimation du rayon d'impact | Ensuite | ✅ | Lu dans le projet dbt quand le dépôt est lu : modèles en aval par les `ref()` (transitifs), exposures dbt qui en dépendent (tableaux de bord, applications, avec propriétaire et lien), lignes de l'échantillon qui ne sortent plus du modèle corrigé. Un usage en aval rend le correctif au moins « moyen » ; 3 usages ou 10 modèles en aval le rendent « élevé », donc soumis à la double validation par défaut. Affiché dans la file de validation et la PR. Lignée d'exécution (OpenLineage) : F-31, plus tard |
| F-24 | Double validation, « quatre yeux » | Ensuite | ✅ | Politique du tenant : deux validateurs distincts à partir d'un niveau de risque (désactivée par défaut depuis le 31/10/2026 : un seul validateur suffit ; réglable dans Administration › Politique) ; « quatre yeux » : la personne qui a signalé l'incident ne peut pas approuver son correctif. La première approbation est enregistrée et notifiée, la Pull Request n'est fusionnée qu'à la seconde ; un rejet suffit seul. Une fusion faite directement chez l'hébergeur sans les approbations exigées ne peut pas être empêchée : elle est tracée et notifiée comme écart à la politique |
| F-29 | Réutilisation d'un correctif validé (seuil de similarité) | Ensuite | ✅ | À l'étape 4, après le catalogue et avant le LLM : correctif fusionné et vérifié d'une panne semblable (même signature, ou similarité d'embeddings au-delà du seuil réglable du tenant, 90 % par défaut, désactivable), réappliqué seulement si chaque fichier du dépôt est identique à son état d'avant ; il repasse par la sandbox et la validation humaine, avec une note qui cite le correctif d'origine |
| F-30 | Retour humain réinjecté dans le classement | Ensuite | ✅ | Avis « bon » ou « mauvais » (motif obligatoire) sur un correctif décidé, un par validateur, depuis le détail de l'incident. Le dernier avis est porté par le souvenir : jugé bon, il passe devant un souvenir équivalent (+5 points de similarité, ce qui compte aussi pour la réutilisation) ; jugé mauvais, il n'est plus proposé. Une règle du catalogue désavouée au moins deux fois dans le tenant, et plus souvent qu'approuvée (rejets, retours arrière, avis négatifs), voit sa confiance réduite de 20 %, avec une note dans le correctif |
| F-36 | Banc d'injection de pannes côté client | Ensuite | ✅ Lancé depuis l'administration sur un pipeline de test : pannes (colonne renommée avec et sans indice, valeurs nulles, formats de date et de nombre) déduites de ses modèles dbt et de l'échantillon de sa source, injectées dans une copie ; parcours réel de l'agent, correctif exécuté dans la sandbox et comparé à la sortie du modèle sain ; taux de réparation, fausses corrections, détail par panne |
| F-10 | Détection du schema drift avant panne | Plus tard | ✅ Contrats de données figés depuis le catalogue de la source PostgreSQL (colonnes et types), comparés chaque heure par le worker ; colonne disparue, type changé, colonne ajoutée ou table disparue notifiés une fois par dérive ; écran dans Intégrations |
| F-31 | Lignée OpenLineage | Plus tard | ✅ Réception des `RunEvent` OpenLineage (`POST /v1/events/lineage`, clé `events:ingest`) ; seules les arêtes job → jeux de données lus et écrits sont gardées. Impact en aval d'un incident (jeux de données non alimentés, jobs dépendants, profondeur 5, 200 nœuds au plus, cycles gérés) affiché sur sa page |

## 5. Socle technique et transverse

| Élément | État | Notes |
| --- | --- | --- |
| Monodépôt (`uv`, `pnpm`) | ✅ | `apps/api`, `apps/worker`, `apps/web`, `packages/core` |
| CI GitHub Actions (tests, Semgrep, Dependabot, scan de secrets) | 🟨 | Workflows exécutés sur la PR ; Semgrep sans alerte (SQL littéral, exceptions justifiées pour les identifiants échappés), actions épinglées par SHA, délai de 7 jours sur les nouvelles versions (uv, pnpm, Dependabot) |
| Projet Supabase dev / préprod / prod | 🟨 | Dev local configuré (`supabase/`, pgvector) ; préprod et prod à créer |
| Schéma de base + RLS sur toutes les tables | ✅ | Schéma `app`, rôle `autorepair_app` sans BYPASSRLS, contexte par transaction |
| Tests d'isolation entre tenants (bloquants) | ✅ | `test_tenant_isolation.py` + garde-fou sur toute nouvelle table ; PostgreSQL obligatoire en CI (`REQUIRE_DB=1`) |
| Chiffrement des secrets par tenant (KMS) | 🟨 | Enveloppe AES-256-GCM, une clé par tenant, rotation. Clé maître AWS KMS (`kms:Encrypt`/`kms:Decrypt` seulement, contexte de chiffrement par tenant et version, reprises sur limitation de débit, cache de 5 min des clés de données, appels hors de la boucle asynchrone), obligatoire en production ; clé locale en dev. Fournisseur ou clé KMS différents détectés avec un message clair ; outil de rechiffrement d'un fournisseur à l'autre (`scripts/rewrap_keys.py`, simulation puis écriture, en une transaction). Reste : essai sur un vrai compte AWS |
| Workflows Inngest (attente de validation, reprises) | ✅ | `handle-incident` (étapes 2 à 7, un déroulé à la fois par incident), reprise planifiée des incidents bloqués, attente durable de la décision humaine (`step.sleep`) avec rappels aux validateurs |
| Graphe d'états de l'agent (7 étapes, 3 tentatives, budgets) | ✅ | 7 étapes, boucle corriger-tester de 3 tentatives, escalade motivée avec ce qui a été appris, budgets LLM par profil, plafond de jetons et durée maximale par incident |
| Intégration LiteLLM + profils + chaîne de repli | ✅ | Profils du client, vérification avant activation, chaîne de repli, budgets (alerte 80 %, coupure 100 %), limite de débit, mesure des appels |
| Analyse statique des correctifs générés | ✅ | SQL en lecture seule, Jinja limité, Python sans réseau, système ou sous-processus, chemins protégés |
| Intégration sandbox (E2B ou Modal) | 🟨 | E2B choisi ; script autonome DuckDB ; modèles dbt rendus et traduits en DuckDB par sqlglot avant envoi |
| Banc d'injection de pannes (≥ 120 pannes, sous-ensemble secret) | ✅ | `make bench` : 120 pannes, 6 catégories, 3 niveaux, sous-ensemble secret ; référence `bench/baseline.json`, barrière en CI |
| Observabilité : Sentry, Langfuse, sonde de disponibilité | ✅ | Sentry pour l'API et le worker (version, service, tenant, incident, étape Inngest ; corps, cookies, en-têtes et variables locales retirés, messages masqués), traces Langfuse de chaque appel LLM rattachées à l'incident (mesures seules par défaut), sonde `GET /health/ready` (API et base) et moniteurs documentés. Interface web : erreurs non rattrapées et erreurs de rendu envoyées sans SDK (enveloppe HTTP), messages masqués, adresses sans requête ni fragment, étiquette du tenant |
| Interface Next.js (FR + EN) | 🟨 | Connexion Supabase Auth (mot de passe ou lien magique, par l'API REST de Supabase), tableau de bord, file de validation, incidents et détail ; administration : agent et pipelines (arrêt d'urgence, niveau d'autonomie), politique du tenant, membres et invitations, export et suppression ;intégrations : GitHub (installation et retour), connecteurs Airflow et PostgreSQL (vérification, affectation aux pipelines), profils LLM (vérification, routage par tâche avec repli, consommation), canaux de notification, webhooks sortants (secret affiché une fois, livraisons) ; réauthentification proposée pour les actions sensibles ; français et anglais ; vérifiée de bout en bout dans Chromium ; composants maison (shadcn/ui non retenu, cahier des charges 1.1) ; essai avec une vraie App GitHub validé le 08/11/2026 |
| Hébergement Vercel + workers | ⬜ | |

## 6. Barrières de qualité et critères go / no-go

| Critère | Cible | Mesure actuelle | État |
| --- | --- | --- | --- |
| Tests d'isolation tenants | 100 % verts, bloquants | 100 %, bloquants en CI | ✅ |
| Taux de réparation (banc) | ≥ 70 % | 81,7 % | ✅ |
| Diagnostic correct | ≥ 90 % | 100 % | ✅ |
| Fausses corrections | ≤ 2 % | 0 % | ✅ |
| Sorties LLM invalides | ≤ 1 % | — | ⬜ |
| Temps moyen de correction | < 5 min | — | ⬜ |
| Écriture prod non validée constatée | 0 | — | ⬜ |
| Test d'intrusion externe | Aucune faille critique | — | ⬜ |
| Restauration de sauvegarde | Réussie | — | ⬜ |
| Clients bêta validant le parcours réel | ≥ 2 | 0 | ⬜ |

## 7. Décisions

### Prises (cahier des charges)

- Supabase (base, auth, stockage, vecteurs), Inngest (workflows), FastAPI + Next.js, LiteLLM, Langfuse, Sentry.
- Agent en graphe d'états Python maison plutôt que LangGraph. Le tenant choisit son moteur (Administration › Politique) : graphe d'états par défaut (règles, catalogue et mémoire d'abord, LLM pour l'inconnu) ou LLM d'abord, avec repli sur les règles et le catalogue ; mêmes étapes, sandbox, budgets et validation.
- Correctifs livrés uniquement par branche + Pull Request.
- SaaS mutualisé, une région UE.

### À prendre

| Sujet | Options | Échéance |
| --- | --- | --- |
| ~~Sandbox~~ | E2B retenu | Décidé le 23/10/2026 |
| Hébergement des workers | Fly.io / Railway / Render | Avant le premier déploiement en préproduction (KMS décidé : AWS KMS, le 24/10/2026) |
| E-mail transactionnel | Resend / Postmark | Avant phase 3 |
| ~~Moteur de workflows dans les tests~~ | Inngest partout : le chapitre 12 du cahier des charges est corrigé (version 1.1) | Décidé le 08/11/2026 |

### Choix d'implémentation (phase 1)

- Isolation : RLS PostgreSQL fondée sur `app.tenant_id` / `app.user_id`, fixés par l'API par transaction après vérification de l'adhésion. Une politique supplémentaire laisse un utilisateur voir ses propres adhésions, pour choisir son tenant.
- Permissions : catalogue de base en code (`Permission`), rôles stockés par tenant ; on ne peut ni attribuer un rôle plus puissant que le sien, ni agir sur un membre plus puissant.
- Audit : chaînage par tenant calculé en base (déclencheur), modification et suppression refusées.
- Jetons : Supabase Auth, vérifiés par JWKS ; HS256 accepté seulement si un secret est configuré.

### Banc d'injection de pannes (référence du 24/10/2026)

| Catégorie | Réparées | Fausses corrections | Arrêtées par la sandbox | Escaladées |
| --- | --- | --- | --- | --- |
| Schéma | 65 % | 0 % | 25 % | 10 % |
| Format de date | 70 % | 0 % | 0 % | 30 % (ambiguës) |
| Format de nombre | 100 % | 0 % | 0 % | 0 % |
| Valeurs nulles ou aberrantes | 100 % | 0 % | 0 % | 0 % |
| Doublons | 70 % | 0 % | 30 % (même clé) | 0 % |
| Encodage | 85 % | 0 % | 0 % | 15 % (fichiers mélangés) |
| **Ensemble** | **81,7 %** | **0 %** | 9,2 % | 9,2 % |

Le banc a révélé quatre défauts, désormais corrigés :
- les logs dbt enveloppés par Airflow n'étaient pas lus, d'où un diagnostic correct de 75 % seulement ;
- une date ambiguë était devinée, ce qui donnait de fausses corrections ;
- un doublon de clé passait le contrôle de lignes identiques ;
- les exceptions à nom qualifié (`psycopg.errors.CharacterNotInRepertoire`) n'étaient pas extraites des traces.

Les scénarios d'encodage portent désormais un vrai chargeur Python (pandas, COPY PostgreSQL) et les octets du fichier reçu. Les valeurs aberrantes ne sont écartées que lorsque le type cible ne peut pas les contenir (limite lue dans l'erreur) ; elles restent en quarantaine, et leur sens (changement d'unité, saisie) reste une décision humaine. Les dates ambiguës et les fichiers mélangés relèvent volontairement de l'humain ou du LLM.

### Points ouverts connus

- Le banc ne mesure encore que le mode déterministe ; il doit tourner pour chaque profil LLM (chapitre 12), avec le sous-ensemble secret hors des prompts.
- Purge planifiée chaque nuit (chapitre 7) : prompts LLM à 30 jours, échantillons à 30 jours, exécutions à 90 jours, incidents clos à 24 mois ; durées raccourcies par la politique du tenant. Un incident dont un correctif porte une validation de moins de 5 ans est conservé.
- À l'effacement d'un tenant, les décisions de validation ne subsistent que dans le journal d'audit (5 ans) ; la ligne du tenant reste, anonymisée, pour rattacher ce journal.

- ~~Incidents restés ouverts sans qualification~~ : reprise planifiée toutes les 5 minutes (`resume-stalled-incidents`).
- L'App GitHub reste à créer chez GitHub (identifiants dans `.env`) et à essayer sur un vrai dépôt : le client est testé contre un faux GitHub. Sans App configurée, le worker lit un dossier local (`DEV_WORKSPACES_DIR`) et ne soumet rien.
- Sans connecteur d'orchestrateur (webhook générique seul), la vérification attend le prochain run signalé.
- L'état « en vérification » complète les états d'incident du chapitre 7 : correctif fusionné, run réussi attendu.
- Les échantillons arrivent avec le webhook (`samples`) ou sont lus dans la source PostgreSQL rattachée au pipeline ; ils sont supprimés à la clôture de l'incident.
- Sans échantillon, ou pour un correctif Python autre qu'un changement d'encodage, le correctif reste `proposed` (non prouvé) et n'ira pas en validation.
- Les logs reçus sont stockés tels quels dans `app.runs` ; le masquage (F-12) doit intervenir avant tout envoi au LLM.
- Audit de sécurité du 08/11/2026, risques résiduels acceptés : `filelock` 3.32.7 (failles TOCTOU sur les fichiers de verrou, exploitables seulement par un compte local du serveur) reste bloqué par `litellm` 1.105 (`filelock<4`) ; la version qui lève la limite (`litellm` 1.108.3, du 07/11/2026) sera prise après le délai de 7 jours de la chaîne d'approvisionnement, soit à partir du 14/11/2026. La garde réseau des cibles des tenants vérifie le DNS juste avant chaque connexion, mais la connexion refait sa propre résolution : un DNS qui basculerait entre les deux (quelques millisecondes) n'est pas couvert. Le jeton de session de l'interface est en `localStorage`, comme le fait le SDK Supabase : il repose sur l'absence de faille XSS (React échappe tout, aucun HTML injecté).

### Revue des couches livrées (23/10/2026)

Corrigé :
- Correctif d'encodage : la vérification acceptait un nom d'encodage PostgreSQL (`WIN1252`) dans du code Python, inconnu de Python ; le nom attendu dépend désormais du contexte.
- Webhooks sortants : le corps de la réponse de l'endpoint n'est plus lu (un endpoint hostile ne peut plus saturer la mémoire du worker).
- Niveau d'autonomie d'un pipeline : authentification récente exigée, comme le demande le chapitre 2.

Reste, sans urgence :
- Un correctif retenu par la politique du tenant n'a pas encore d'action pour être soumis manuellement ; l'humain repart de l'incident.
- L'export RGPD garde une connexion à la base pendant tout le téléchargement ; à déporter vers un fichier en stockage objet si les volumes grandissent.
- Webhooks : le DNS est vérifié avant l'envoi, mais une résolution qui changerait entre la vérification et la connexion n'est pas exclue (rebinding).

### Revue des couches livrées (24/10/2026)

Corrigé :
- E-mail et Slack : une panne réseau du fournisseur (délai dépassé, connexion refusée) n'était pas traitée comme un échec d'envoi. Elle interrompait la distribution des notifications du tenant sans avancer le curseur, si bien que les messages déjà partis étaient renvoyés au passage suivant ; à la création d'une invitation, elle renvoyait une erreur 500 alors que l'invitation existait.
- Copie WORM du journal : après une panne entre le dépôt d'un lot et son enregistrement, le même lot ne pouvait plus être redéposé (objet verrouillé), ce qui bloquait la copie du tenant. Un objet identique déjà présent est désormais accepté ; un contenu différent reste refusé.
- Rôles personnalisés : une invitation expirée empêchait de supprimer le rôle qu'elle proposait ; seule une invitation encore valable le retient.

Reste, sans urgence :
- Un tenant dont la chaîne d'audit est rompue échoue à chaque copie horaire ; l'échec est compté par la tâche mais ne déclenche pas encore d'alerte.

## 8. Risques suivis

| Risque | Niveau | Statut / action en cours |
| --- | --- | --- |
| Périmètre trop large pour un développeur seul | Élevé | Se limiter à la tranche verticale de la phase 2 |
| Fausse correction qui passe les tests | Élevé | Banc avec sorties attendues à construire tôt |
| Méfiance des clients | Élevé | Niveau 1 par défaut, PR uniquement |
| Faille dans le code généré par l'IA | Critique | CI Semgrep/Dependabot ; relecture ligne par ligne des changements RLS, auth et secrets avant fusion (ch. 8) |

## 9. Journal

| Date | Événement |
| --- | --- |
| 23/10/2026 | Rédaction du cahier des charges. Création de `CONTEXTE.md` et `AVANCEMENT.md`. |
| 23/10/2026 | Mise en place de l'environnement de développement : workspace uv (Python 3.12) et pnpm, API FastAPI, worker Inngest, interface Next.js, Supabase local, Makefile, CI (tests, Semgrep, gitleaks) et Dependabot. |
| 23/10/2026 | Phase 1 — couche données (tenants, rôles, invitations, audit chaîné, RLS), couche API (`/v1`, Supabase Auth, permissions), coffre de secrets par tenant. 48 tests Python dont la suite d'isolation. |
| 23/10/2026 | Comptes de service et clés d'API ; pipelines, autonomie et arrêt d'urgence ; détection par webhook (F-05, F-08, F-09) ; qualification par règles (F-11) exécutée par le worker Inngest. 124 tests Python. |
| 23/10/2026 | Agent, étapes 3 et 4 : mémoire d'incidents par tenant (F-28), catalogue de cinq correctifs déterministes (F-14, F-16) testés par exécution DuckDB, correctifs enregistrés et exposés par l'API ; reprise planifiée des incidents bloqués. 151 tests Python. |
| 23/10/2026 | Agent, étape 5 : sandbox E2B (sans réseau) et exécuteur local, contrôles F-19, rapport de preuve F-20, échantillons reçus par le webhook. 166 tests Python. |
| 23/10/2026 | Connecteur GitHub (F-06) et étapes 6 et 7 : risque, branche et Pull Request (F-22). Boucle complète testée de l'échec à la PR. 180 tests Python. |
| 23/10/2026 | Validation et application (F-23, F-25) : webhook GitHub signé, approbation et rejet par l'API, vérification par le run suivant, retour arrière automatique par Pull Request, mémoire alimentée. 190 tests Python. |
| 23/10/2026 | Banc d'injection de pannes (120 pannes) et barrière en CI ; règle de format de nombre ; abstention sur les dates ambiguës ; clé des doublons vérifiée en sandbox. Réparation 59,2 %, diagnostic 100 %, fausses corrections 0 %. 204 tests Python. |
| 23/10/2026 | Couche LLM : masquage (F-12), profils du client et passerelle LiteLLM (chapitre 5), analyse statique, qualification et correctifs par le LLM (F-15) avec 3 tentatives et escalade. 272 tests Python. |
| 23/10/2026 | Connecteurs : socle commun (secrets, santé) et Airflow (F-03) : scrutation des runs, tâches et logs, relance après fusion (F-25). 278 tests Python. |
| 23/10/2026 | Source PostgreSQL en lecture seule (F-07) : échantillon lu par l'agent quand le run n'en fournit pas. 283 tests Python. |
| 23/10/2026 | Notifications e-mail et Slack (F-32) tirées du journal d'audit ; pannes de connecteur journalisées. 290 tests Python. |
| 23/10/2026 | Tableau de bord (F-34), export du journal d'audit (F-33), purge planifiée selon les durées du chapitre 7. 295 tests Python. |
| 23/10/2026 | CI de sécurité au vert : SQL constant écrit en littéral, actions GitHub épinglées par SHA, délai de 7 jours sur les dépendances, permission gitleaks, test de notifications stabilisé. |
| 23/10/2026 | Correctif d'encodage (F-14) : octets bruts reçus par le webhook, encodage déduit sans doute possible, appel visé par la trace, preuve par décodage en sandbox (F-18). Banc : réparation 73,3 % (cible 70 % atteinte), fausses corrections 0 %. 304 tests Python. |
| 23/10/2026 | Facturation (ex-F-37, ex-chapitre 12) retirée du cahier des charges et du projet : permission `billing:manage` supprimée, chapitres suivants renumérotés (tests 12, feuille de route 13, risques 14). |
| 23/10/2026 | File de validation (F-21) exposée par l'API : correctifs soumis avec diff, preuve, confiance et rayon d'impact. 306 tests Python. |
| 23/10/2026 | Webhooks sortants et limites de débit de l'API (F-35). Dernier reste de facturation retiré du cahier des charges (risque « Abus des inscriptions »). 317 tests Python. |
| 23/10/2026 | Administration (F-38) : politique du tenant, durées de conservation raccourcies, export RGPD, suppression programmée du tenant. Colonne `plan` (facturation) retirée ; clé étrangère runs → incidents corrigée. 328 tests Python. |
| 23/10/2026 | Revue des couches livrées : trois défauts corrigés (nom d'encodage selon le contexte, corps des réponses de webhook non lu, authentification récente pour le niveau d'autonomie). Fusion dans `main`. |
| 24/10/2026 | Interface web : connexion Supabase Auth, tableau de bord (F-34), file de validation avec décision (F-21, F-23), incidents ; FR et EN ; parcours vérifié dans Chromium contre l'API. |
| 24/10/2026 | Interface d'administration (F-26, F-27, F-38, F-01) : agent et pipelines, politique, membres et invitations par lien, export et suppression du tenant, création du premier tenant. Parcours propriétaire, invité et jeton ancien vérifiés dans Chromium. |
| 24/10/2026 | Fusion de l'interface dans `main` (PR #16). Écran des intégrations : GitHub, connecteurs et affectation, profils LLM et routage, notifications, webhooks. API : pipelines avec leurs connecteurs, lecture du routage LLM (`GET …/llm/assignments`). |
| 24/10/2026 | Intégrations fusionnées (PR #17). E-mail : invitations envoyées avec leur lien (F-01) ; l'e-mail « correctif prêt à valider » mène à l'écran de décision, canal « email » tracé (F-23). |
| 24/10/2026 | Rôles personnalisés (F-01) dans l'API et l'interface ; copie WORM du journal d'audit vers S3 Object Lock (F-33), tâche horaire `archive-audit-log`. Permission `billing:manage` retirée des rôles existants. |
| 24/10/2026 | Fusion dans `main` (PR #19). Revue des couches livrées : trois défauts corrigés (panne réseau des envois, reprise de la copie WORM, invitation expirée retenant un rôle). |
| 24/10/2026 | Revue fusionnée (PR #20). Filtrage des valeurs aberrantes (F-14) : quarantaine des lignes hors des limites du type cible. Banc : 81,7 % de réparations (73,3 % avant), valeurs 100 %, toujours 0 % de fausses corrections. |
| 24/10/2026 | Explication du diagnostic par le LLM (F-13) : reformulation en langage clair, citations vérifiées contre les données transmises, affichée dans l'interface et la PR. |
| 24/10/2026 | Fusion dans `main` (PR #21). Embeddings de la mémoire d'incidents (F-28) : passerelle LLM (`embed`), vectorisation et réindexation en tâche de fond, recherche par similarité à l'étape 3. |
| 24/10/2026 | Source de fichiers sur stockage S3 en lecture seule (F-07) : fichiers cités par l'échec lus sous le préfixe, rattachés au run, testés en sandbox. Signature SigV4 partagée avec la copie WORM du journal. |
| 24/10/2026 | Fusion dans `main` (PR #22). GitLab (F-06) : connexion par jeton de projet ou de groupe, Merge Requests, décisions depuis l'interface et par webhook ; hébergeur et dépôt réglables par pipeline. |
| 24/10/2026 | Fusion dans `main` (PR #23). Double validation et politique « quatre yeux » (F-24) : approbations individuelles, fusion à la dernière requise, écart signalé si la fusion se fait chez l'hébergeur. |
| 24/10/2026 | Réutilisation d'un correctif validé (F-29) : seuil de similarité réglable, réapplication sur fichiers identiques uniquement, origine « mémoire » dans la PR. |
| 24/10/2026 | Fusion dans `main` (PR #24). Retour humain réinjecté dans le classement (F-30) : avis sur les correctifs décidés, mémoire réordonnée, confiance des règles désavouées réduite. |
| 24/10/2026 | Rayon d'impact en aval (F-17) : graphe des `ref()` et exposures dbt, lignes de l'échantillon touchées, niveau de risque relevé en conséquence. Dépendance PyYAML déclarée (déjà présente via LiteLLM). |
| 24/10/2026 | Fusion dans `main` (PR #25). Script `scripts/install.sh` (prérequis, dépendances, `.env`, Supabase local, `apps/web/.env.local`, relançable sans risque) et guide `docs/INSTALLATION.md` (premier parcours, intégrations, préproduction, dépannage). Redirections de Supabase Auth locales vers `/auth/callback`. |
| 24/10/2026 | Fusion dans `main` (PR #26). Installation sous Windows sans `make` ni bash : `install.cmd` / `dev.cmd`, `scripts\\autorepair.ps1` (prérequis par winget, toutes les cibles du Makefile), configuration et lancement des services en Python multiplateforme (`scripts/configure.py`, `scripts/dev.py`), `.gitattributes`, export OpenAPI en UTF-8. Job de CI sur Windows réel. |
| 24/10/2026 | Fusion dans `main` (PR #27). Clé maître des secrets sur AWS KMS (décision du 24/10/2026), obligatoire en production : la production n'est plus bloquée par le chiffrement. |
| 25/10/2026 | Installation automatique des prérequis manquants. Linux et macOS : uv (installateur officiel, repli GitHub), Node.js 22 (archive nodejs.org vérifiée par SHA-256) et pnpm (corepack) dans `~/.local`, sans `sudo`, `PATH` ajouté une seule fois au profil ; `make` n'est plus requis ; `--dry-run`, `--no-install`. Windows : winget par défaut (uv, Node.js, pnpm, Git, Docker Desktop), repli sans droits d'administrateur, `-DryRun`, `-NoInstall`. Job de CI sur une image Ubuntu nue. |
| 25/10/2026 | Refonte de l'interface (F-34) : système de design (couleurs, thème clair, sombre ou système, palette de graphiques validée pour le daltonisme), navigation latérale avec tiroir mobile, état de l'agent visible partout. Tableau de bord restructuré : ce qui attend une décision en tête, indicateurs de qualité comparés aux objectifs du cahier des charges (réparation ≥ 70 %, fausses corrections ≤ 2 %) et à la période précédente, activité quotidienne, répartition par état, incidents récents, origine des correctifs, coût LLM, premiers pas d'un tenant neuf, période 7/30/90 jours et actualisation automatique. API : série quotidienne, correctifs en attente et période précédente dans `/dashboard`. |
| 25/10/2026 | Refonte des autres pages dans le style du tableau de bord. File de validation : filtre de risque à compteurs, liste à jauge de confiance, fiche du correctif avec chiffres clés et barre de décision toujours visible (approbations, quatre yeux). Détail d'un incident : diagnostic mis en avant, tentatives de correctif en frise, panneau de détails, preuves et trace repliables. Intégrations et Administration en onglets adressables (`#git`, `#llm`, `#team`…), tableaux, pastilles d'état et formulaires harmonisés. Guide d'installation mis à jour (repères de l'interface, chemins des réglages). |
| 25/10/2026 | Windows : démarrage de Supabase protégé contre les ports réservés par WinNAT (erreur « access permissions » sur 54322). Le script détecte les plages exclues, redémarre WinNAT s'il est lancé en administrateur, sinon donne la commande exacte ; il signale aussi un port déjà pris par un autre programme. Dépannage complété dans le guide. |
| 25/10/2026 | Simulation locale de bout en bout (`docs/SIMULATION.md`, `make simulate`, `scripts\autorepair.ps1 simulate`) : base « client » PostgreSQL locale avec rôle en lecture seule, dépôt dbt local en panne (colonne renommée), pipeline, source, compte de service et clé préparés dans le tenant, échec envoyé à l'API. Test automatique du scénario jusqu'au correctif testé en sandbox, avec l'échantillon lu dans la base locale. |
| 25/10/2026 | Modèles de langage locaux : fournisseurs **Ollama** et **LM Studio** (migration `20261025000100`), adresse par défaut, aucune clé, chat en JSON structuré et embeddings routés vers le bon point d'entrée. Plateforme hébergée : `localhost`, adresses privées et HTTP simple refusés pour l'URL d'un modèle. Interface : aide de démarrage du serveur ; guide d'installation et dépannage complétés. |
| 25/10/2026 | Base locale tenue à jour : `make dev` / `dev.cmd` appliquent les migrations en attente avant de lancer l'API et le worker (sans jamais effacer la base), nouvelle commande `make db-migrate` / `scripts\autorepair.ps1 db-migrate`. Évite le refus `llm_profiles_provider_check` pour Ollama et LM Studio sur une base installée avant la migration `20261025000100`. |
| 25/10/2026 | Démonstration en un clic (développement) : bouton « Lancer une démo » du tableau de bord (`POST /v1/tenants/{id}/demo`, 404 hors développement) qui crée la base « client » locale, la relie au tenant comme source, crée le pipeline dbt en panne et fait échouer son run ; la page de l'incident suit l'agent en direct (échec reçu, diagnostic, correctif, sandbox, validation), rafraîchie toutes les 3 s tant qu'il travaille. Scénario partagé (`autorepair_core.demo`) avec `make simulate` ; `make dev` / `dev.cmd` complètent `.env`. Essai réel de bout en bout : API, worker et Inngest, correctif testé en 2 s. |
| 25/10/2026 | Budget de l'agent par incident et attente de validation (migration `20261025000200`) : plafond de jetons LLM (200 000 par défaut) et durée maximale de travail (30 min) réglables dans la politique ; une fois l'un atteint, la passerelle n'appelle plus de modèle et l'agent escalade avec le motif (`tentatives`, `jetons`, `durée`), noté sur l'incident, dans le journal et dans la notification. Après soumission, le workflow Inngest attend durablement la décision et relance les validateurs (toutes les 24 h par défaut, trois rappels au plus, notification `fix.validation_reminder` vers la file de validation). Page de l'incident : encadré « Confié à un humain ». 404 tests Python. |
| 25/10/2026 | Observabilité (chapitre 11) : erreurs de l'API et du worker vers Sentry, étiquetées par service, tenant et incident, y compris les étapes Inngest en échec (middleware) ; aucune donnée client (corps, cookies, en-têtes d'authentification, variables locales retirés, messages masqués). Chaque appel LLM part vers Langfuse en tâche de fond (modèle, jetons, coût, latence, statut), rattaché à la trace de son incident ; contenu joint seulement sur option. Sonde `GET /health/ready` (503 si la base est injoignable) et moniteurs externes documentés. |
| 25/10/2026 | Essai réel avec une App GitHub : guide pas à pas (`docs/SIMULATION.md`, section 6) du dépôt de démonstration poussé sur GitHub jusqu'à la Pull Request approuvée depuis la File de validation, webhook facultatif par tunnel. La démonstration garde désormais le dépôt hébergé choisi pour son pipeline. |
| 25/10/2026 | Sentry dans l'interface web, sans dépendance ajoutée : erreurs non rattrapées (`error`, `unhandledrejection`) et erreurs de rendu (`app/error.tsx`) envoyées en enveloppe HTTP, étiquetées par tenant, messages masqués, adresses sans requête ni fragment. |
| 25/10/2026 | Bitbucket Cloud (F-06, migration `20261025000300`) : connexion par jeton d'accès limité, lecture du dépôt, Pull Request, décisions depuis l'interface et webhook signé (HMAC, secret au coffre, adresse propre au tenant). Routage des hébergeurs à jeton (GitLab, Bitbucket) unifié. |
| 25/10/2026 | Connecteurs Prefect, Dagster et dbt Cloud (F-04, migration `20261025000400`) : runs terminés, logs d'échec, sonde et relance, derrière une interface commune à tous les orchestrateurs ; fonction Inngest `poll-orchestrators` (toutes les 2 minutes). Interface : formulaires dédiés. |
| 25/10/2026 | Contrats de données (F-10, migration `20261025000500`) : schéma attendu des tables d'un pipeline, comparé chaque heure au catalogue de sa source (fonction `check-data-contracts`) ; dérive notifiée avant la panne (`contract.drift_detected`). API `/contracts`, écran dans Intégrations › Orchestrateurs et sources. |
| 25/10/2026 | Lignée OpenLineage (F-31, migration `20261025000600`) : événements reçus sur `/v1/events/lineage`, graphe d'impact en aval d'un incident (`/incidents/{id}/lineage`), panneau « Impact en aval » sur la page de l'incident. Contrats et lignée inclus dans l'export RGPD. |
| 25/10/2026 | Sécurité des comptes (F-02, migration `20261025000700`) : double authentification TOTP et SSO SAML / OIDC dans l'interface (page Sécurité du compte, étape de code à la connexion, boutons SSO) ; exigences du tenant appliquées par l'API sur le niveau d'assurance et la méthode de connexion du jeton. |
| 25/10/2026 | Provisionnement SCIM 2.0 (F-02, migration `20261025000800`) : API `/scim/v2` (Users, ServiceProviderConfig, ResourceTypes) authentifiée par un jeton propre au tenant, dont seule l'empreinte est gardée ; rôle des membres provisionnés au choix ; écran dans Administration › Équipe et rôles. |
| 25/10/2026 | Banc d'injection de pannes du client (F-36, migration `20261025000900`) : `POST /pipelines/{id}/bench`, fonction Inngest `run-bench`, comparaison à la sortie saine faite dans la sandbox (le SQL du client ne s'exécute jamais dans le worker) ; onglet Administration › Banc de pannes. |
| 25/10/2026 | Outil de rechiffrement des clés des tenants (`scripts/rewrap_keys.py`) : de la clé maître locale vers AWS KMS, sans toucher aux secrets, en une transaction, avec simulation ; refus d'un coffre mixte. |
| 26/10/2026 | GitHub seul hébergeur Git : GitLab et Bitbucket retirés (code, API, interface, documentation ; migration `20261026000100` qui supprime leurs connexions et secrets, l'historique des décisions étant gardé). Création de l'App GitHub en un clic par manifeste : `make github-app` / `scripts\autorepair.ps1 github-app`, réglages préremplis, `.env` complété par le script. |
| 30/10/2026 | Création de l'App GitHub : sans adresse publique, le manifeste ne déclare plus de webhook (GitHub refusait l'adresse `localhost`, même inactive) ; un webhook sur `localhost` est refusé par le script avec la marche à suivre. |
| 30/10/2026 | Simulation locale : la sandbox locale lance son processus dans un fil (sous Windows, la boucle de `uvicorn --reload` ne crée pas de sous-processus asyncio et l'agent restait bloqué à l'étape de test) ; en développement, un dépôt sans « / » reste un dossier local même quand l'App GitHub est configurée (le banc échouait sur « dépôt GitHub invalide ») ; bouton « Nettoyer la démo » et `DELETE /v1/tenants/{id}/demo`. Moteur de l'agent au choix du tenant (migration `20261030000100`) : graphe d'états (défaut) ou LLM d'abord. |
| 30/10/2026 | Documentation et messages sans `make` : commandes Windows (`install.cmd`, `dev.cmd`, `scripts\autorepair.ps1 …`), équivalents `uv run python scripts/…` pour Linux et macOS ; le Makefile reste pour la CI. |
| 30/10/2026 | Sandbox locale en UTF-8 (`-X utf8`) : sous Windows, le rapport accentué ne se relisait plus (`UnicodeDecodeError` dans le banc). Pannes de l'agent visibles (migration `20261030000200`) : l'étape en cause, le message masqué et la date sont notés sur l'incident (exception ou arrêt : dépôt introuvable, correctif non testable, pas de connexion GitHub), affichés sur la page de l'incident et en tête de la file de validation, effacés quand l'étape réussit. |
| 30/10/2026 | File de validation sans Pull Request : un correctif testé qu'aucune Pull Request ne porte (dépôt local de la démonstration, pas de connexion GitHub, correctif retenu par la politique du tenant) entre quand même dans la file, avec la mention « pas de Pull Request » ; l'agent attend la décision et relance les validateurs comme d'habitude. |
| 30/10/2026 | Décision sur un correctif sans Pull Request : approuver ou rejeter depuis la file de validation enregistre la décision sans rien fusionner ni fermer chez GitHub (l'interface répondait « correctif non soumis ou déjà décidé »). |
| 30/10/2026 | Suivi de la réparation après un rejet : l'étape « testé » restait affichée « en cours » ; elle est terminée et l'étape de validation marquée en échec, avec l'explication (incident clos, rejet retenu par la mémoire, nouvel incident si le pipeline échoue de nouveau). |
| 31/10/2026 | Intégrations modifiables : connecteurs (orchestrateurs et sources), profils LLM et canaux de notification se modifient sur place (`PATCH`), secret gardé s'il n'est pas ressaisi, journalisé ; un profil LLM dont le modèle, l'adresse ou la clé change repasse par la vérification. |
| 31/10/2026 | Essai réel GitHub : le jeton limité au dépôt était refusé (422) quand la casse du dépôt saisi sur le pipeline différait du nom réel (`Pipeline-ETL` pour `pipeline-etl`). Le nom exact est retrouvé parmi les dépôts de l'installation ; un dépôt où l'App n'est pas installée est nommé dans l'erreur, avec les dépôts accessibles. |
| 31/10/2026 | Dépôts GitHub connectés affichés dans Intégrations (compte, dépôts ouverts à l'App, lien de gestion chez GitHub) avec déconnexion (`DELETE /git/connections/github`, journalisée). Pause et relance de l'agent sur un incident depuis sa page (migration `20261031000100`, `POST /incidents/{id}/pause` et `/relaunch`) : la pause ne touche que cet incident ; la relance lève la pause, efface la dernière panne et republie l'incident. Un seul validateur suffit par défaut (double validation désactivée, réglable). |
| 31/10/2026 | Correctif soumis sans Pull Request : la cause est enregistrée (migration `20261031000200`, `pr_skipped_reason` : politique du tenant, correctif préparé depuis un dossier local, pas de connexion GitHub) et affichée avec le remède dans la file de validation et sur l'incident. |
| 31/10/2026 | Catalogue éprouvé sur un vrai projet dbt (Jaffle Shop, dépôt d'essai `pipeline-etl` avec Airflow et PostgreSQL) : correctif limité au modèle en panne (les modèles en aval, les contrats et les scripts ne sont plus touchés), renommage dans les seules déclarations `sources:` du YAML, format de date lu explicitement quand le modèle fait un `cast(… as date)`, séparateur de milliers reconnu (« 1,000 »), filtre de quarantaine sur la colonne d'entrée (PostgreSQL refuse l'alias, DuckDB l'accepte), valeur hors limite mesurée sur l'expression écrite et plage observée sur les nombres reçus en texte. Les six pannes du dépôt d'essai sont réparées et vérifiées avec le vrai dbt sur PostgreSQL ; banc inchangé (81,7 %, 0 % de fausses corrections). Formulaire « Nouveau pipeline » dans Intégrations. |
| 01/11/2026 | « Dépôt du pipeline introuvable » dit maintenant la cause exacte : aucun dépôt renseigné sur le pipeline, dépôt GitHub sans App configurée pour l'agent, GitHub non connecté au tenant, dossier local absent. |
| 01/11/2026 | Suppression d'un incident depuis sa page (migration `20261101000100`, `DELETE /incidents/{id}`, administrateur avec authentification récente) : diagnostic, correctifs, rapports et décisions effacés par cascade ; runs et mémoire d'incidents conservés ; journal d'audit `incident.deleted`. Refusée tant qu'un correctif attend une décision ou sa vérification. |
| 01/11/2026 | Panne hors de portée de l'agent (par exemple un `git clone` refusé, code 128) : l'encadré de l'incident dit « aucun correctif connu pour cette panne : à traiter par un humain » au lieu de laisser l'incident sembler bloqué au diagnostic. |
| 01/11/2026 | Agent en pause (arrêt d'urgence du tenant, pause du pipeline ou de l'incident) ou pipeline au niveau « Observation » : la raison est notée sur l'incident, qui ne semble plus bloqué sans explication. |
| 01/11/2026 | Suppression groupée depuis la liste des incidents (cases à cocher, `POST /incidents/delete`) : mêmes règles qu'à l'unité, les incidents refusés sont gardés et listés avec la raison. |
| 08/11/2026 | Cahier des charges passé en version 1.1, aligné sur le produit livré : périmètre de la version 1 figé (chapitre 15) ; GitHub seul, un validateur par défaut, exigences ajoutées F-39 à F-44 (moteur de l'agent, gestion des incidents, pannes expliquées, intégrations modifiables, démonstration, banc d'essai réel), niveaux d'autonomie 2 et 3, décisions dans Slack et Teams, passerelle pour modèles privés et sources MySQL, Snowflake et BigQuery reportés. Essai réel GitHub validé (F-06). |
| 08/11/2026 | Phase de stabilisation : restes de l'époque multi-hébergeurs retirés (`GitHubSubmitter` en double de `GitHosting`, paramètre `provider` des Pull Requests, `poll_airflow`, `get_pipeline`) ; interface : icône, `fetchHealth` et trois textes inutilisés retirés ; toutes les dépendances Python et web vérifiées comme utilisées. Worker : les tâches périodiques qui servent plusieurs tenants (scrutation des orchestrateurs, contrats, alertes, webhooks, mémoire) traitent chaque tenant à part, et une panne chez l'un est journalisée et signalée à Sentry sans priver les autres ; lecture des événements et échantillonnage factorisés. `scripts/install.sh` conforme à la règle Semgrep `ifs-tampering`. |
| 08/11/2026 | Audit de sécurité. Historique Git des deux dépôts (toutes branches) : aucun secret ni fichier sensible versionné, seulement des valeurs d'exemple. Corrigé : SSRF des connecteurs (orchestrateurs, entrepôt, S3) et des serveurs de modèles sur la plateforme hébergée, avec résolution DNS à l'enregistrement et avant chaque connexion (`network.py`) ; démarrage refusé hors développement si `INNGEST_DEV` vaut `true` ou si la clé Inngest manque (le worker accepterait sinon des appels non signés) ; en-têtes de sécurité de l'interface (cadres tiers interdits, `nosniff`, HSTS…) ; `certifi` à jour ; `adm-zip` et `minimatch` (outils de développement) forcés en version corrigée ; `.env.example` sans commande `make`. `pipeline-etl` : jeton GitHub hors de l'URL et du disque, ports limités au poste. Vérifié sans écart : jetons Supabase, signatures des webhooks, clés d'API hachées, état OAuth signé, fonctions SQL privilégiées, chemins des correctifs, sandbox. |
| 09/11/2026 | Pannes de l'agent mieux expliquées. « Aucun correctif connu » donne maintenant pourquoi le LLM n'a rien proposé : aucun profil actif affecté à la génération de correctifs (le modèle n'est alors pas appelé), aucun fichier du dépôt lié à la panne, appel en échec (profil, adresse et erreur), réponse hors format, aucune modification, fichier inventé ou refus du contrôle statique, ou worker sans coffre de secrets. Un arrêt définitif (`agent_error_final`) n'affiche plus « l'agent réessaie seul » mais demande de corriger la cause puis de relancer l'agent. |
| 19/11/2026 | Interface : passe de design (méthode « unslop »). Rampe graphite neutre et un seul accent, l'encre bleue du relecteur, au lieu de l'indigo par défaut ; plus de dégradé violet, de logo en tuile dégradée, d'icônes « étincelles », de libellés en majuscules espacées ni de points finaux sur les phrases courtes. Cartes de chiffres sans icône décorative ; graphiques avec un seul accent (résolus, en attente de décision) et des pas neutres ; état actif de la navigation par une marche de surface. Diff des correctifs présenté comme un relevé : fichier en tête, numéros de ligne avant et après. Signature : le rail de réparation en cinq étapes, repris en miniature dans la liste des incidents et sur le tableau de bord. Encadrés d'avertissement adoucis en thème sombre. |
| 19/11/2026 | Tableau de bord : bande vide sous le contenu en fin de défilement, la barre latérale s'arrêtant avant le bas de la page. Cause : le tableau de données du graphique d'activité, réservé aux lecteurs d'écran, portait `sr-only` ; un tableau ignore la hauteur de 1 px et ses 30 lignes allongeaient la page. Il est désormais masqué par un bloc qui l'enveloppe. |
| 19/11/2026 | Interface : page **Pipelines** (Pilotage). Liste des pipelines avec leur raccordement en quatre points (orchestrateur, source de données, dépôt, agent) et leur dernier incident ; fiche par pipeline avec le schéma de raccordement (état de chaque maillon et erreur du connecteur en panne), ses incidents, ses contrats de données et ses réglages (rattachements, dépôt, niveau d'autonomie, pause), selon les permissions. Administration › Agent et pipelines ne garde que l'arrêt d'urgence et renvoie vers les fiches ; Intégrations ne garde que les comptes externes. **Chronologie de l'incident** : nouvelle route `GET /incidents/{id}/timeline` (lecture des incidents), tirée du journal d'audit de l'incident et de ses correctifs, détails filtrés ; affichée sur la page de l'incident, horodatée, du signalement à la décision. |
| 19/11/2026 | Intégrations, section par section (méthode « unslop »). **Modèles de langage** : vue « qui répond, tâche par tâche », chaque tâche avec son modèle et son relais, une tâche sans modèle actif signalée en rouge ; profils lisibles (fournisseur par son nom, niveau d'envoi en clair, date et temps de vérification, consommation face au budget). **Orchestrateurs et sources** : deux groupes par rôle, état daté et erreur en clair, pipelines qui utilisent chaque connecteur, ajout guidé par type (listes de choix au lieu de texte libre), « Tout vérifier ». **Dépôts Git** : étapes de mise en place, correspondance dépôts ↔ pipelines avec les dépôts attendus mais fermés à l'App en tête. **Notifications** : alertes pour l'équipe et événements pour les systèmes, règle de chaque canal en clair, événements traduits et groupés par famille, bande des dernières livraisons. Formulaires d'ajout repliés, suppression en action discrète. |
| 19/11/2026 | Administration, section par section (méthode « unslop »). **Agent** : arrêt d'urgence en interrupteur qui dit l'état, pipelines avec leur point d'état ; « comment l'agent travaille » en deux choix expliqués ; ses limites (jetons, temps, réutilisation d'un correctif validé) avec leur unité. **Politique** rangée par question : quand un correctif part en validation (confiance en %, fichiers, double validation, relance, quatre yeux), données et confidentialité (colonnes sensibles en étiquettes, échantillons, conservations avec leur plafond), accès (2FA, SSO) ; barre d'enregistrement qui compte les modifications et permet de les annuler. **Équipe** : invitation en tête, membres avec initiales ; matrice « qui peut quoi » (rôles × permissions en clair, groupées par famille) où se crée un rôle personnalisé ; nouvelle carte **comptes de service et clés d'API** (création avec permissions, clé montrée une seule fois avec copie, expiration, dernière utilisation, révocation, désactivation). **Données** : journal d'audit du plus récent au plus ancien, filtre par famille, vérification de la chaîne, archives verrouillées, export CSV/JSON ; actions sensibles à part (export complet, suppression et son annulation). API : `GET /audit-events` accepte `newest_first` et `before_seq`. |
| 20/11/2026 | Administration › Politique et Agent : réglages alignés sur une même colonne. Chaque réponse (nombre, liste, case à cocher) a la même largeur ; l'unité passe dans le champ, avec une largeur fixe pour que les nombres restent alignés. |
| 20/11/2026 | Nouveau pipeline : le champ d'identifiant porte un libellé court selon l'orchestrateur (DAG Airflow, déploiement Prefect, job Dagster ou dbt Cloud, identifiant de la source) avec un exemple adapté ; les quatre champs sont alignés sur leur bas. |
| 20/11/2026 | Sécurité : Next.js 16.4.3 → 16.4.6. Corrige sept failles modérées (GHSA-mfr8-8qww-v76h, GHSA-vc7v-qv4w-wrv8, GHSA-7qx7-33qx-rqx2, GHSA-f3mh-rxg3-f5g2, GHSA-pc58-hwjq-p385, GHSA-rhh4-g77r-r9qj, GHSA-vvgp-ww4w-46vf : fuites et empoisonnement de cache, contournement du rejet SVG, exposition de cookie HttpOnly, injection de réponse) ; `pnpm audit` ne signale plus rien. `eslint-config-next` reste en 16.4.3 : sa 16.4.6 tire `eslint-import-resolver-typescript` dont pnpm signale une perte d'attestation de provenance (possible prise de contrôle du paquet) ; outil de développement seulement, non concerné par les failles. |
| 27/11/2026 | Page de connexion (méthode « unslop ») : écran partagé. À gauche, le formulaire, e-mail d'abord puis au choix mot de passe ou lien par e-mail en onglets ; le SSO d'entreprise devient un lien discret qui reprend le domaine de l'e-mail saisi ; une phrase dit ce que fait le produit. À droite (grands écrans), une réparation type dans le langage de l'application : panne dbt reçue, diagnostic, diff du correctif sur `stg_payments`, contrôles en sandbox, Pull Request à valider (seule couleur de l'écran) et rail de réparation. La double authentification reprend la même mise en page. |
| 27/11/2026 | Page de connexion : la carte de réparation à droite devient une animation en SVG, sans nom de modèle. Un pipeline en graphe tombe en panne (le nœud passe au rouge, l'aval s'éteint), l'agent le diagnostique, le correctif part sur une branche, sept contrôles passent en sandbox et la Pull Request est envoyée ; le flux repart. Cycle de 14 s, synchronisé avec le rail des cinq étapes ; sans animation (réglage « moins de mouvement »), l'image reste sur l'état réparé. Styles dans `globals.css` (préfixe `rl-`) : la configuration Turbopack du projet traite tous les `.css` comme globaux. |
