# Cahier des charges — Pipeline auto-réparateur (SaaS)

Oct 23, 2026 · @KiraDV — version 1.2 du 7 décembre 2026, alignée sur le produit livré : la version 1.1 du 8 novembre 2026 a figé le périmètre de la version 1 ; la version 1.2 y ajoute le système multi-agent et la vérification de l'accès aux dépôts (chapitre 15).

## 1. Contexte, vision et périmètre

Le produit est une plateforme SaaS multi-clients qui détecte la panne d'un pipeline de données, diagnostique sa cause, propose un correctif testé en sandbox, puis le soumet à validation humaine avant toute application. Il ne touche jamais la production sans accord, sauf si le client active explicitement un niveau d'autonomie limité.

**Problème adressé.** Un pipeline ETL s'arrête à cause d'un changement de schéma, d'un format de date modifié ou de valeurs aberrantes. Un ingénieur lit les logs, comprend, corrige et relance. Ce cycle coûte des heures et retarde les rapports et les décisions en aval.

**Principes directeurs**

- **Sécurité d'abord :** l'agent n'a aucun accès en écriture à la production. Il propose, prouve par un test, et un humain décide.
- **Déterministe d'abord, LLM en dernier recours :** un catalogue de correctifs connus est essayé avant tout appel au modèle.
- **LLM agnostique :** aucun fournisseur imposé. Le client apporte sa propre clé, choisit son fournisseur, son modèle et son endpoint.
- **Configuration entièrement côté client :** connecteurs, LLM, politiques d'autonomie, seuils, notifications et règles de masquage se règlent par le tenant, depuis l'interface ou l'API, sans intervention de l'éditeur.
- **Isolation par tenant :** données, secrets, mémoire d'incidents et exécutions ne sont jamais partagés entre clients.
- **Traçabilité totale :** chaque diagnostic, correctif, test et validation est journalisé et rejouable.

**Périmètre de la version 1**

|  | Inclus | Exclu |
| --- | --- | --- |
| Pannes | Schéma (colonne renommée, ajoutée, supprimée, type changé), format de date ou de nombre, valeurs nulles ou aberrantes, doublons, encodage, violation de contrainte | Pannes d'infrastructure (cluster, réseau, quotas cloud) |
| Pipelines | Batch en Python, SQL et dbt, versionnés dans Git | Streaming temps réel (Kafka, Flink), prévu en phase ultérieure |
| Orchestrateurs | Airflow, Prefect, Dagster, dbt Cloud, webhook générique | Remplacement ou pilotage complet de l'orchestrateur |
| Hébergement Git | GitHub, par une application installée | GitLab et Bitbucket, retirés de la version 1 |
| Validation | Interface web et lien d'e-mail, Pull Request GitHub ; notifications e-mail et Slack | Boutons de décision dans Slack et Teams ; application sans trace d'audit |

**Hypothèse structurante.** Le correctif d'un pipeline est un changement de code ou de configuration. Le client connecte donc le dépôt GitHub du pipeline, et le produit livre ses correctifs sous forme de branche et de Pull Request, jamais par modification directe. Sans Pull Request possible (dépôt local, pas de connexion GitHub, correctif retenu par la politique du tenant), le correctif prouvé entre quand même dans la file de validation avec la cause affichée : approuver enregistre la décision, et le diff est appliqué à la main.

## 2. Acteurs, rôles et permissions

Les droits suivent le principe du moindre privilège. Chaque tenant gère ses propres utilisateurs et peut définir des rôles personnalisés à partir des permissions de base.

| Rôle | Qui | Peut faire | Ne peut pas |
| --- | --- | --- | --- |
| Propriétaire du tenant | Responsable de la plateforme données | Tout : SSO, clés LLM, suppression du tenant | — |
| Administrateur | Data engineer senior | Connecteurs, politiques d'autonomie, configuration LLM, utilisateurs | Supprimer le tenant |
| Validateur | Data engineer, responsable de pipeline | Approuver ou rejeter un correctif, relancer un diagnostic | Modifier les connecteurs ou les clés |
| Lecteur | Analyste, manager | Consulter incidents, métriques, rapports | Approuver, modifier |
| Auditeur | Sécurité, conformité | Lire le journal d'audit et exporter les preuves | Toute modification |
| Compte de service | Intégrations CI, scripts | Appels API limités à un périmètre et à une durée | Accès à l'interface |
| Administrateur éditeur | Équipe support de la plateforme | Supervision technique, sans accès aux données ni aux secrets des clients | Lire les logs ou échantillons d'un tenant |

**Règles transverses**

- Un seul validateur suffit par défaut. Le tenant peut exiger deux validateurs distincts à partir d'un niveau de risque, et activer la politique « quatre yeux » : le correctif ne peut alors pas être approuvé par la personne qui a déclenché le diagnostic.
- Toute action sensible (changement de clé LLM, de politique d'autonomie, export d'audit) demande une nouvelle authentification.

## 3. Exigences fonctionnelles

Le produit est construit par un seul développeur assisté par l'IA. Les exigences étaient classées en trois vagues : **MVP** (ce qu'il faut pour le premier client payant), **Ensuite** (après les retours des clients pilotes) et **Plus tard** (seulement si des clients réels le demandent). Dans la version 1.1, toutes celles qui restent au périmètre sont livrées ; les exigences F-39 à F-44 ont été ajoutées en cours de route, F-45 à F-50 en version 1.2, et ce qui sort du périmètre est marqué « Reporté ».

| ID | Module | Exigence | Vague |
| --- | --- | --- | --- |
| F-01 | Comptes | Inscription, création d'un tenant, invitation d'utilisateurs, rôles du chapitre 2, via un service d'identité managé | MVP |
| F-02 | Comptes | SSO SAML / OIDC, authentification à deux facteurs, SCIM pour le provisionnement | Ensuite |
| F-03 | Connecteurs | Connecteur Airflow : lecture des DAG runs, tâches et logs via l'API REST | MVP |
| F-04 | Connecteurs | Connecteurs Prefect, Dagster et dbt Cloud ; dbt Core par le webhook ou l'orchestrateur qui l'exécute | Ensuite |
| F-05 | Connecteurs | Webhook générique : le client pousse un événement d'échec avec logs et contexte | MVP |
| F-06 | Connecteurs | Connexion GitHub par application installée (créée en un clic par manifeste), droits limités au dépôt choisi ; dépôts connectés affichés, déconnexion depuis l'interface. GitLab et Bitbucket : retirés | MVP |
| F-07 | Connecteurs | Sources de données en lecture seule : PostgreSQL et fichiers au MVP ; MySQL, Snowflake et BigQuery ensuite | MVP |
| F-08 | Détection | Réception en temps réel de l'échec d'un run, avec dédoublonnage des alertes | MVP |
| F-09 | Détection | Extraction automatique du message d'erreur, de la trace, de la tâche et du jeu de données concernés ; quand l'opérateur ne remonte qu'un échec générique (« Bash command failed »), la cause écrite plus haut par la commande (erreur dbt, clonage impossible) | MVP |
| F-10 | Détection | Détection du schema drift avant la panne, par comparaison à un contrat de données (sources PostgreSQL) | Plus tard, livré |
| F-11 | Diagnostic | Classification de la panne dans une taxonomie (schéma, format, valeurs, doublons, encodage, contrainte, inconnue) | MVP |
| F-12 | Diagnostic | Échantillonnage des données fautives avec masquage des champs sensibles avant tout envoi au LLM | MVP |
| F-13 | Diagnostic | Cause probable expliquée en langage clair, avec score de confiance et éléments de preuve | MVP |
| F-14 | Correctif | Catalogue de règles déterministes (renommage, conversion de format, filtrage d'aberrantes, cast de type, dédoublonnage) | MVP |
| F-15 | Correctif | Génération par LLM pour les cas non couverts, sous contraintes de format (diff structuré) | MVP |
| F-16 | Correctif | Trois formes de correctif : patch de code, patch de mapping ou schéma, mise en quarantaine de lignes | MVP |
| F-17 | Correctif | Estimation du rayon d'impact : tables, lignes, pipelines et tableaux de bord en aval | Ensuite |
| F-18 | Sandbox | Exécution du correctif sur un échantillon dans une sandbox managée, sans réseau ni accès à la production | MVP |
| F-19 | Sandbox | Tests automatiques : le pipeline corrigé passe, le schéma de sortie est conforme, aucune régression sur les données saines | MVP |
| F-20 | Sandbox | Rapport de preuve joint au correctif : entrées, sorties, métriques, durée | MVP |
| F-21 | Validation | File de validation avec diff, preuve de test, score de confiance et rayon d'impact | MVP |
| F-22 | Validation | Création automatique d'une branche et d'une Pull Request portant le correctif et son rapport | MVP |
| F-23 | Validation | Approbation et rejet depuis l'interface et l'e-mail, avec commentaire obligatoire au rejet ; boutons de décision dans Slack et Teams reportés | MVP |
| F-24 | Validation | Double validation à partir d'un niveau de risque, politique « quatre yeux » ; désactivées par défaut (un seul validateur) | Ensuite |
| F-25 | Validation | Après approbation : fusion, relance du pipeline, vérification du succès, retour arrière automatique en cas d'échec | MVP |
| F-26 | Autonomie | Niveau par pipeline : observation et suggestion (validation obligatoire) ; validation allégée et auto-application reportées | MVP |
| F-27 | Autonomie | Interrupteur d'arrêt d'urgence par tenant et par pipeline | MVP |
| F-28 | Mémoire | Stockage de chaque incident résolu (logs nettoyés, diagnostic, correctif, résultat) dans une base vectorielle propre au tenant | MVP |
| F-29 | Mémoire | Réutilisation d'un correctif validé pour une panne similaire, avec seuil de similarité réglable | Ensuite |
| F-30 | Mémoire | Retour de l'humain (correctif jugé bon ou mauvais) réinjecté dans le classement | Ensuite |
| F-31 | Lignée | Graphe de dépendances via OpenLineage pour l'analyse d'impact en aval | Plus tard, livré |
| F-32 | Notifications | Alertes par e-mail et Slack, par gravité et par pipeline ; canaux modifiables et mis en pause ; autres canaux reportés | MVP |
| F-33 | Audit | Journal immuable : qui a validé quoi, quand, avec quelle preuve ; export CSV et JSON | MVP |
| F-34 | Tableau de bord | Incidents ouverts, taux de réparation, temps moyen de correction, fausses corrections, coût LLM | MVP |
| F-35 | API | API REST publique versionnée, clés d'API par compte de service, webhooks sortants | MVP |
| F-36 | Évaluation | Banc d'injection de pannes que le client lance sur ses propres pipelines de test | Ensuite |
| F-38 | Administration | Espace d'administration : configuration LLM, politiques, rétention, suppression et export des données | MVP |
| F-39 | Agent | Moteur choisi par le tenant : graphe d'états (défaut : règles, catalogue et mémoire d'abord) ou LLM d'abord, avec repli sur les règles | Ajoutée, livrée |
| F-40 | Incidents | Pause et relance de l'agent sur un incident ; suppression d'un incident, à l'unité ou par sélection, refusée tant qu'un correctif attend une décision | Ajoutée, livrée |
| F-41 | Incidents | Panne de l'agent visible sur l'incident et dans la file de validation : étape, cause masquée, remède (dépôt introuvable, agent en pause, aucun correctif connu, correctif sans Pull Request) | Ajoutée, livrée |
| F-42 | Intégrations | Modification sur place des connecteurs, profils LLM et canaux de notification ; création et suppression d'un pipeline depuis l'interface (suppression refusée tant qu'un correctif attend une décision) | Ajoutée, livrée |
| F-43 | Démonstration | Démonstration locale en un clic (base source, pipeline dbt en panne, réparation suivie en direct) et son nettoyage | Ajoutée, livrée |
| F-44 | Évaluation | Banc d'essai réel, dépôt `pipeline-etl` : Airflow, entrepôt PostgreSQL, dbt Jaffle Shop et six pannes simulées, de la panne à la Pull Request fusionnée | Ajoutée, livrée |
| F-45 | Agent | Système multi-agent : le graphe de l'agent coordonne des agents spécialisés, chacun avec son rôle, ses consignes, son format de réponse et son modèle ; désactivés par défaut, jamais bloquants (chapitre 4) | Ajoutée (1.2), livrée |
| F-46 | Agent | Agent relecteur : relit le correctif proposé par le LLM avant la sandbox, l'approuve ou le renvoie une fois au correcteur avec des remarques citant le correctif | Ajoutée (1.2), livrée |
| F-47 | Agent | Correcteurs par catégorie : un spécialiste par catégorie de la taxonomie (F-11), avec sa méthode ; correcteur général pour une panne inconnue | Ajoutée (1.2), livrée |
| F-48 | Agent | Analyste de données : confronte la cause du diagnostic à l'échantillon masqué ; confirme, ou met en doute et abaisse la confiance, sans changer la catégorie | Ajoutée (1.2), livrée |
| F-49 | Agent | Profils d'agent par pipeline : moteur, agents spécialisés et modèles LLM par tâche propres à un pipeline (la chaîne du tenant reste en repli, embeddings exclus) ; sans profil, réglages du tenant | Ajoutée (1.2), livrée |
| F-50 | Connecteurs | Vérification à la demande de l'accès de l'agent au dépôt de chaque pipeline : branche, commit, modèles dbt, ou motif précis de l'échec | Ajoutée (1.2), livrée |

## 4. L'agent IA

L'agent est un graphe d'états à sept étapes. Chaque étape se teste seule, a un budget de temps et de coût, et écrit son résultat dans la base. Le LLM n'intervient qu'aux étapes qui le demandent. Le tenant choisit le moteur : **graphe d'états** (défaut, tableau ci-dessous) ou **LLM d'abord**, où le modèle qualifie et propose en premier, les règles, le catalogue et la mémoire servant de repli ; sans profil LLM actif, le graphe d'états s'applique. Les étapes, la sandbox, les budgets et la validation humaine sont les mêmes dans les deux cas.

**Système multi-agent** (F-45 à F-49 ; stratégie détaillée dans `docs/SYSTEME_MULTI_AGENT.md`). Le graphe ci-dessous est le **coordinateur** : il garde l'ordre des étapes, les budgets, la sandbox et la validation humaine. Il peut consulter des **agents spécialisés**, chacun avec son rôle, ses consignes, son format de réponse et sa tâche LLM, donc son modèle.

| Agent | Étape | Tâche LLM | Rôle et effet |
| --- | --- | --- | --- |
| Analyste de données | 2. Qualifier | Analyse des données | Confronte la cause à l'échantillon masqué (jamais brut). Confirme, ou met en doute : la confiance est alors ramenée à 0,5 au plus. Ne change jamais la catégorie ; ses observations vérifiables rejoignent les preuves du diagnostic |
| Correcteurs par catégorie | 4. Corriger | Génération de correctif | Un spécialiste par catégorie (schéma, format, valeurs, doublons, encodage, contrainte) ajoute sa méthode aux consignes du correcteur ; panne inconnue : correcteur général |
| Relecteur | 4. Corriger, avant la sandbox | Relecture | Approuve le correctif du LLM, ou le renvoie une fois au correcteur avec des remarques citant le correctif ; si la reprise échoue, le premier correctif poursuit |

Règles communes : chaque agent est **désactivé par défaut** ; il **ne bloque jamais** l'incident (sans modèle, réponse invalide, budget atteint : le coordinateur continue comme sans lui et note pourquoi) ; il **ne peut qu'ajouter des exigences**, jamais contourner l'analyse statique, la sandbox, les seuils ni la validation humaine ; une citation ou une valeur absente des données reçues est écartée ; ses jetons comptent dans le budget de l'incident et son passage figure dans la chronologie. Les agents vivent à l'intérieur des étapes existantes : un incident en cours n'est pas affecté par une mise à jour.

**Profils d'agent** (F-49). Un profil nommé fixe le moteur, les agents spécialisés actifs et, s'il le souhaite, un modèle par tâche (qualification, analyse des données, génération de correctif, relecture, explications) ; affecté à un pipeline, il remplace pour ce pipeline seulement ces réglages du tenant. Si un modèle du profil échoue, la chaîne du tenant prend le relais. Les embeddings restent ceux du tenant, pour que la mémoire d'incidents compare des vecteurs d'un seul modèle. Seuils, budgets, conservation et validation restent ceux du tenant.

| # | Étape | Entrée | Sortie | LLM |
| --- | --- | --- | --- | --- |
| 1 | Détecter | Événement d'échec de l'orchestrateur | Incident créé, logs et contexte attachés | Non |
| 2 | Qualifier | Logs, trace, échantillon masqué | Catégorie de panne et signature normalisée | Non pour les cas connus, oui sinon |
| 3 | Chercher en mémoire | Signature de l'incident | Correctifs passés similaires, classés par similarité | Non |
| 4 | Corriger | Diagnostic, code du pipeline en lecture seule | Correctif : règle du catalogue, réutilisation, ou diff généré | Seulement si aucune règle ne couvre le cas |
| 5 | Tester | Correctif, échantillon isolé | Rapport de preuve : succès ou échec, métriques | Non |
| 6 | Évaluer le risque | Correctif, graphe de dépendances | Score de confiance et rayon d'impact | Non |
| 7 | Soumettre | Correctif prouvé | Pull Request et demande de validation | Non |

Si le test de l'étape 5 échoue, l'agent retourne à l'étape 4 avec l'erreur du test en contexte. Après trois tentatives, ou à l'épuisement du budget, il s'arrête et escalade vers un humain avec tout ce qu'il a appris.

**Niveaux d'autonomie** (réglés par pipeline, par le client)

| Niveau | Comportement | Usage typique |
| --- | --- | --- |
| 0. Observation | Diagnostic seul, aucun correctif proposé | Premiers jours, pipelines critiques |
| 1. Suggestion | Correctif proposé et testé, jamais appliqué sans validation | Défaut à l'inscription |
| 2. Validation allégée | Un seul clic suffit pour les correctifs à faible risque | Pipelines internes courants — reporté |
| 3. Auto-application | Application automatique des seules règles du catalogue à faible risque, avec retour arrière | Pipelines non critiques, activé explicitement — reporté |

Un correctif ne passe au niveau 3 que si trois conditions sont réunies : la règle vient du catalogue, son score de confiance dépasse le seuil du client, et son rayon d'impact reste sous la limite fixée.

**Garde-fous**

- **Outils en liste blanche :** lire les logs, lire un échantillon, lire le dépôt, exécuter en sandbox, proposer un correctif. Aucun outil n'écrit en production.
- **Données non fiables :** logs et données sont traités comme du contenu à analyser, jamais comme des instructions. Ils sont encadrés et signalés au modèle comme tels, pour contrer l'injection de prompt.
- **Sorties contraintes :** le modèle répond dans un schéma structuré (diff, catégorie, confiance). Toute réponse hors schéma est rejetée.
- **Analyse statique avant exécution :** le correctif généré est refusé s'il appelle le réseau, le système de fichiers hors de son dossier, des sous-processus ou des secrets.
- **Budgets :** trois tentatives au plus, plafond de jetons et durée maximale par incident, tous réglables par le client.
- **Retour arrière :** chaque application garde la version précédente et se défait en un clic ou automatiquement si la relance échoue.
- **Agents spécialisés bornés :** désactivés par défaut, sans effet sur les garde-fous ci-dessus, consultés uniquement par le coordinateur ; une panne d'agent ne bloque jamais un incident.
- **Arrêt d'urgence :** un interrupteur suspend l'agent pour un pipeline ou pour tout le tenant ; une pause est aussi possible sur un seul incident.
- **Arrêts expliqués :** quand l'agent ne peut pas avancer (dépôt illisible, agent en pause, aucun correctif connu, panne hors de sa portée comme un accès Git refusé), la cause et le remède s'affichent sur l'incident : il ne reste jamais bloqué sans explication.

## 5. Configuration du LLM côté client

La plateforme n'embarque aucun modèle et ne détient aucune clé LLM : chaque tenant apporte la sienne et choisit son fournisseur. Sans configuration LLM, l'agent fonctionne quand même en mode déterministe (catalogue de règles et mémoire d'incidents) et signale les cas qu'il ne peut pas traiter.

**Fournisseurs pris en charge**, via une couche d'abstraction unique (LiteLLM ou équivalent) :

| Famille | Exemples | Remarque |
| --- | --- | --- |
| API cloud directes | OpenAI, Anthropic, Google Gemini, Mistral, Cohere | Clé du client |
| Cloud d'entreprise | Azure OpenAI, AWS Bedrock, Google Vertex AI | Région et identité choisies par le client |
| Agrégateurs | OpenRouter et équivalents | Un seul compte, plusieurs modèles |
| Serveurs de modèles locaux | Ollama, LM Studio | Adresse locale par défaut, sans clé ; en développement ou sur une adresse publique en production |
| Endpoint compatible OpenAI | vLLM, passerelle interne | URL libre, pour les modèles auto-hébergés |

**Profils LLM.** Le client crée autant de profils qu'il veut. Chaque profil porte les paramètres suivants :

| Paramètre | Détail |
| --- | --- |
| Fournisseur et URL de base | Choisis dans la liste ou saisis librement |
| Modèle | Identifiant du modèle chez le fournisseur |
| Clé ou identité | Secret chiffré, jamais réaffiché ; ou rôle cloud (IAM) quand le fournisseur le permet |
| Paramètres de génération | Température, longueur maximale, délai d'attente, nombre de reprises |
| Plafonds | Budget mensuel en jetons ou en monnaie, limite de requêtes par minute |
| Confidentialité | Niveau d'envoi des données (voir ci-dessous) et rétention des requêtes |

**Affectation par tâche.** Le client relie un profil à chaque tâche : qualification (un petit modèle rapide suffit), analyse des données et relecture (agents spécialisés, chapitre 4), génération de correctif (un modèle plus fort), explications pour les humains, et embeddings pour la mémoire d'incidents. Un modèle différent pour la relecture et pour la génération de correctif croise utilement deux regards. Il définit aussi une chaîne de repli : si le premier profil échoue ou dépasse son budget, le suivant prend le relais.

**Vérification à l'enregistrement.** Chaque profil subit un test de connexion, puis un test de capacités : sortie structurée respectée, taille de contexte suffisante, latence mesurée. Le client voit le résultat avant d'activer le profil. Une évaluation rapide sur un jeu de pannes intégré donne un score indicatif, pour comparer deux modèles avant de choisir.

**Niveaux d'envoi des données** (par profil)

1. **Métadonnées seules :** schéma, statistiques de colonnes, message d'erreur. Aucune valeur de donnée ne part.
2. **Échantillon masqué :** quelques lignes dont les champs sensibles sont remplacés par des jetons. C'est le défaut.
3. **Échantillon brut :** réservé aux modèles auto-hébergés ou aux contrats de confidentialité du client, avec confirmation explicite d'un administrateur.

**Modèles privés.** En version 1, le modèle doit être joignable par une URL protégée par une clé (en HTTPS et sur une adresse publique hors développement). La passerelle légère installée dans le réseau du client, qui ouvrirait une connexion sortante chiffrée vers la plateforme, est reportée.

**Coûts et transparence**

- Les appels LLM sont payés par le client directement à son fournisseur. La plateforme n'ajoute aucune marge dessus.
- Chaque appel est mesuré (jetons, coût estimé, latence, tâche, incident) et visible dans le tableau de bord.
- Alerte à 80 % du budget, coupure automatique à 100 % avec bascule sur le repli ou sur le mode déterministe.
- Le client règle la conservation des prompts et des réponses, jusqu'à la rétention zéro : seules les métriques restent.

**Embeddings.** Le modèle d'embeddings est lui aussi choisi par le client. Changer de modèle change la dimension des vecteurs : la plateforme réindexe alors la mémoire d'incidents en tâche de fond, sans interruption du service.

## 6. Architecture technique et choix d'outils

L'architecture se compose de cinq plans : expérience (interface et API), contrôle (comptes, politiques), exécution de l'agent, données, et plateforme (hébergement et surveillance). Le projet est conduit par un seul développeur assisté par l'IA : chaque outil est donc un service managé, courant et bien documenté, pour qu'il y ait le moins possible de composants à exploiter. Le plan d'exécution de l'agent reste séparé du reste et n'a jamais d'accès direct aux bases des clients.

&#91;embedded content: architecture · 5 plans, 1 zone isolée\]

Les deux flèches latérales sont les seules sorties de l'agent : vers les fournisseurs LLM choisis par le client, et vers ses orchestrateurs et dépôts Git. Le correctif généré ne s'exécute que dans la sandbox, que l'agent atteint par la flèche du bas.

| Couche | Choix retenu | Alternative | Raison |
| --- | --- | --- | --- |
| Interface web | Next.js (React, TypeScript), Tailwind ; composants maison (shadcn/ui non retenu) | Remix | L'écosystème que les assistants de code maîtrisent le mieux |
| API | FastAPI (Python 3.12), Pydantic, OpenAPI avec client TypeScript généré | Django REST | Même langage que l'agent ; le client généré évite tout décalage entre interface et API |
| Base, authentification, stockage, vecteurs | Supabase : PostgreSQL avec Row-Level Security, pgvector, Storage, Auth | Neon + Clerk | Quatre services en un, isolation par tenant au niveau de la base |
| SSO d'entreprise | Supabase Auth : SSO SAML et OIDC, double authentification TOTP ; SCIM 2.0 propre à la plateforme | WorkOS, Clerk, Keycloak | Pas de serveur d'identité à exploiter |
| Workflows durables | Inngest | Trigger.dev, Temporal Cloud | Un incident peut attendre une validation des jours : reprises, délais et attentes sans serveur à gérer |
| Agent | Graphe d'états en Python typé, avec une boucle bornée ; moteur « LLM d'abord » au choix du tenant ; coordinateur d'agents spécialisés construits sur la passerelle LLM, sans bibliothèque d'agents | LangGraph, CrewAI | Moins d'abstraction, plus simple à faire générer et corriger par l'IA ; l'état durable reste dans Inngest. CrewAI écarté : une « crew » s'exécute d'un bloc (pas de reprise étape par étape) et contournerait la passerelle du tenant (masquage, budgets, clés chiffrées) |
| Passerelle LLM | LiteLLM en bibliothèque dans les workers, versions épinglées | SDK de chaque fournisseur | Un seul code pour tous les fournisseurs du chapitre 5, repli et mesure des coûts, sans serveur de plus |
| Traces LLM | Langfuse cloud | OpenLLMetry | Coût, latence et qualité des appels par tenant et par incident |
| Sandbox d'exécution | E2B, sans réseau, nouvelle instance par exécution ; exécuteur local réservé au développement | Modal ; conteneurs gVisor auto-gérés, plus tard | C'est la partie la plus risquée : l'isolation vient du fournisseur, pas d'un montage maison |
| Données dans la sandbox | DuckDB, modèles dbt rendus et traduits par sqlglot | pandas, Polars | Exécution sur échantillon ; les écarts entre DuckDB et PostgreSQL sont couverts par le banc d'essai réel (F-44) |
| Connecteurs | Un module Python par système, exécuté par les workers | — | Ajout d'un système sans toucher au cœur |
| Secrets (clés LLM des clients) | Chiffrement applicatif par enveloppe, une clé par tenant, clé maître AWS KMS en production | Supabase Vault | Jamais de clé en clair en base |
| Erreurs et logs | Sentry, logs de l'hébergeur | Grafana Cloud | Deux outils à surveiller au lieu de cinq |
| Notifications | E-mail transactionnel (Resend) et Slack ; Teams reporté | Postmark | Le message mène à l'écran de décision ; boutons de décision dans Slack et Teams reportés |
| Hébergement | Vercel (interface), Fly.io, Railway ou Render (workers Python) | Kubernetes seulement si un client l'exige | Déploiement à chaque fusion, aucun serveur à administrer |
| Intégration continue | GitHub Actions, Semgrep, Dependabot | GitLab CI | Tests, analyse statique et scan des dépendances automatiques |
| Dépôt | Un seul dépôt, uv pour Python, pnpm pour le web ; installation et commandes sous Windows sans make (`install.cmd`, `dev.cmd`, script PowerShell) | — | Un contexte unique pour l'assistant de code |

**Modes de déploiement.** La version 1 est un SaaS mutualisé, hébergé chez des services managés dans une région de l'Union européenne. Un environnement dédié et un déploiement dans le réseau du client restent possibles plus tard, mais hors périmètre tant qu'aucun client ne l'exige.

## 7. Modèle de données et multi-tenance

Toutes les tables métier portent un identifiant de tenant, et PostgreSQL applique l'isolation lui-même par Row-Level Security : une requête sans contexte de tenant ne retourne rien. Les durées de conservation ci-dessous sont des valeurs par défaut que chaque tenant peut raccourcir.

| Entité | Contenu | Conservation par défaut |
| --- | --- | --- |
| Tenant, utilisateur, rôle | Organisation, comptes, appartenances, rôles personnalisés | Durée du contrat |
| Connecteur | Type, paramètres, référence vers le secret chiffré, état de santé | Durée du contrat |
| Pipeline | Identifiant côté orchestrateur, dépôt Git, niveau d'autonomie, contrat de données, profil d'agent | Durée du contrat |
| Exécution (run) | Statut, durées, tâche en échec, référence vers les logs | 90 jours |
| Incident | Signature, catégorie, état (ouvert, diagnostiqué, en validation, résolu, rejeté), pipeline concerné | 24 mois |
| Diagnostic | Cause, éléments de preuve, score de confiance, profil LLM utilisé | 24 mois |
| Correctif | Forme (code, mapping, quarantaine), diff, origine (règle, mémoire, LLM), rayon d'impact | 24 mois |
| Rapport de test | Entrées et sorties de la sandbox, métriques, version de l'image | 24 mois |
| Validation | Qui, quand, décision, commentaire, lien de la Pull Request | 5 ans, avec l'audit |
| Mémoire d'incident | Vecteur, signature, correctif validé, retour humain | Jusqu'à suppression par le tenant |
| Profil LLM et affectation | Fournisseur, modèle, référence du secret, plafonds, niveau de confidentialité | Durée du contrat |
| Appel LLM | Tâche, jetons, coût, latence, incident ; prompt et réponse selon la rétention choisie | 30 jours, ou zéro |
| Politique | Seuils de confiance, limites de rayon d'impact, règles de masquage, canaux de notification, moteur de l'agent et agents spécialisés actifs | Durée du contrat |
| Profil d'agent | Nom, moteur, agents spécialisés, modèles par tâche ; pipelines qui le suivent | Durée du contrat |
| Événement d'audit | Acteur, action, objet, horodatage, empreinte chaînée | 5 ans |

**Isolation entre tenants**

- **Base :** Row-Level Security sur chaque table, contexte de tenant fixé à chaque requête. Un environnement dédié, avec sa propre base, est proposé aux clients qui l'exigent.
- **Objets et secrets :** une clé de chiffrement distincte par tenant, avec rotation.
- **Mémoire vectorielle :** recherche toujours filtrée par tenant. La mémoire d'un client n'alimente jamais celle d'un autre.
- **Catalogue de règles :** il est commun à tous les clients, mais ne contient que des règles génériques écrites par l'éditeur, jamais de données ni de correctifs issus d'un tenant.
- **Workers :** chaque tâche s'exécute avec un jeton limité à un seul tenant.

**Journal d'audit.** Il est en ajout seul : chaque événement contient l'empreinte du précédent, ce qui rend toute altération détectable. Une copie est exportée régulièrement vers un stockage objet verrouillé en écriture (WORM).

## 8. Sécurité, confidentialité et conformité

Le produit lit des logs et des échantillons de données d'entreprise et exécute du code généré : la sécurité fait partie du cœur du produit. Le tableau suit les menaces propres à ce type de plateforme.

| Menace | Mesures |
| --- | --- |
| Injection de prompt par un log ou une donnée | Contenu non fiable encadré et signalé au modèle ; sorties en schéma strict ; outils en liste blanche ; aucun outil d'écriture en production |
| Correctif malveillant ou dangereux généré par le LLM | Analyse statique avant exécution ; sandbox sans réseau ; revue humaine du diff ; double validation si fort impact |
| Évasion de la sandbox | Sandbox managée (E2B ou Modal) sans réseau, système de fichiers jetable, CPU, mémoire et durée plafonnés, une sandbox neuve par exécution |
| Fuite de données entre tenants | Row-Level Security, clés de chiffrement par tenant, jetons de tâche limités à un tenant, tests automatiques d'isolation en intégration continue |
| Fuite de données vers le fournisseur LLM | Trois niveaux d'envoi, masquage des champs sensibles, rétention zéro possible, modèles auto-hébergés via la passerelle client |
| Vol ou abus d'une clé LLM ou d'un secret | Chiffrement par enveloppe, secret jamais réaffiché, rotation, plafonds de dépense, alertes d'usage anormal, accès réservé aux administrateurs |
| Compromission d'un compte | 2FA, SSO, sessions courtes, nouvelle authentification pour les actions sensibles, alertes de connexion inhabituelle |
| Faille dans la chaîne logicielle | Analyse des dépendances (Dependabot) et du code (Semgrep), versions épinglées |
| Abus de l'API | Limites de débit par clé et par tenant, clés à portée et durée limitées, journalisation |
| Application d'un mauvais correctif en production | Retour arrière automatique, interrupteur d'arrêt d'urgence, niveau d'autonomie 3 désactivé par défaut |

**Protection des données**

- Chiffrement en transit (TLS 1.3) et au repos (AES-256), clés gérées par un KMS.
- Masquage automatique des données personnelles avant tout envoi à un LLM : détection par règles, expressions régulières et liste de colonnes marquées par le client.
- Les échantillons de données sont temporaires : supprimés à la clôture de l'incident, sauf conservation demandée par le tenant.
- Les connecteurs de sources n'utilisent que des comptes en lecture seule, que le client crée et contrôle.

**Conformité**

- **RGPD :** accord de sous-traitance (DPA) signé avec chaque client, registre des sous-traitants (hébergeur, fournisseurs de services managés), hébergement dans la région choisie, droit d'accès, d'export et d'effacement exécutable depuis l'interface, notification de violation sous 72 heures.
- **Sur mesure pour la finance :** journal d'audit complet, séparation des rôles, conservation configurable, environnement dédié disponible, compatible avec les exigences de clients bancaires.
- **Certifications visées :** aucune au départ ; SOC 2 Type I à engager quand un client l'exige.
- **Contrôles externes :** test d'intrusion externe avant le premier client payant puis chaque année, et relecture ligne par ligne de tout changement touchant l'authentification, la RLS, les secrets ou la sandbox.

## 9. Exigences non fonctionnelles

Ces cibles sont dimensionnées pour un développeur seul : elles ne montent d'un cran que lorsque des clients payants l'exigent. Elles sont à valider avec les clients pilotes puis à ajuster selon les mesures réelles.

| Catégorie | Exigence | Cible |
| --- | --- | --- |
| Disponibilité | Interface et API | 99,5 % par mois |
| Réactivité | Création de l'incident après réception de l'échec | Moins de 5 secondes |
| Réactivité | Diagnostic déterministe, sans LLM | Moins de 60 secondes |
| Réactivité | Diagnostic et correctif avec LLM, jusqu'à la demande de validation | 95 % des incidents sous 5 minutes |
| Réactivité | Pages de l'interface | 95 % des requêtes sous 500 ms |
| Capacité | Charge à l'ouverture commerciale | 50 tenants, 1 000 pipelines, 500 échecs par heure en pointe |
| Capacité | Montée en charge | Par les paliers de l'hébergeur, sans réécriture |
| Sandbox | Démarrage | Moins de 5 secondes |
| Sandbox | Limites par exécution | 100 000 lignes ou 50 Mo d'échantillon, 10 minutes, mémoire plafonnée |
| Reprise | Perte de données maximale (RPO) | 1 heure, par restauration à un instant donné chez le fournisseur de base |
| Reprise | Durée de remise en service (RTO) | 4 heures |
| Sauvegardes | Fréquence et conservation | Quotidienne, 14 jours ; test de restauration chaque trimestre |
| Sécurité | Correction des vulnérabilités | Critique sous 7 jours, élevée sous 30 jours |
| Fiabilité de l'agent | Écriture en production sans validation, hors auto-application | Zéro |
| Qualité de l'agent | Fausses corrections approuvées puis annulées | 2 % ou moins |
| Accessibilité | Parcours principaux de l'interface | WCAG 2.2 niveau AA visé |
| Langues | Interface et notifications | Français et anglais |
| Qualité du code | Tests obligatoires sur l'isolation entre tenants, l'agent et la sandbox | Bloquants en intégration continue |
| Support | Délai de première réponse | 2 jours ouvrés par e-mail |
| Documentation | API et guides | Référence OpenAPI à jour, guide par connecteur, guide de configuration LLM |

## 10. Infrastructure, déploiement et environnements

L'infrastructure repose entièrement sur des services managés : il n'y a aucun serveur ni cluster à administrer. Le développeur ne gère que le code et la configuration, qui sont versionnés dans le dépôt.

| Composant | Service | Remarque |
| --- | --- | --- |
| Interface web | Vercel | Déploiement à chaque fusion, aperçu par branche |
| API et workers | Fly.io, Railway ou Render | Conteneurs Python, mise à l'échelle par paliers |
| Base, authentification, stockage | Supabase | Row-Level Security, sauvegardes et restauration à un instant donné |
| Workflows | Inngest | Reprises et attentes de validation |
| Sandbox | E2B ou Modal | Aucun réseau, nouvelle instance par exécution |
| Surveillance | Sentry, Langfuse cloud, logs de l'hébergeur | Un seul canal d'alerte |

**Environnements**

| Environnement | Usage | Données |
| --- | --- | --- |
| Développement | Travail quotidien en local, avec les services émulés | Données synthétiques |
| Préproduction | Projet séparé sur chaque service, tests complets et banc d'injection de pannes | Données synthétiques, jamais de données clients |
| Production | Clients | Données réelles |

**Chaîne de livraison**

1. Branche courte et Pull Request obligatoire, même seul, pour garder une trace du diff.
2. Tests unitaires et d'intégration, tests d'isolation entre tenants, analyse statique (Semgrep), scan des dépendances et des secrets.
3. Déploiement automatique en préproduction, puis banc d'injection de pannes avant chaque nouvelle version de l'agent.
4. Mise en production par la fusion sur la branche principale, avec retour arrière en un clic chez l'hébergeur.
5. Fonctionnalités à risque protégées par des interrupteurs (feature flags), activables par tenant.

**Autres dispositions**

- Migrations de base compatibles avec l'ancienne et la nouvelle version, pour déployer sans arrêt.
- Région : une seule au lancement (Union européenne), une seconde ouverte seulement à la demande de clients.
- Continuité : restauration de sauvegarde testée chaque trimestre, et export régulier de la base hors du fournisseur.
- Suivi du coût d'infrastructure par tenant et par réparation.

## 11. Observabilité, exploitation et support

Un développeur seul ne peut pas surveiller dix outils : la surveillance se limite à ce qui déclenche vraiment une action, et toutes les alertes arrivent sur un seul canal. Tout est étiqueté par tenant et par incident.

| Signal | Outil | Exemples de mesures et d'alertes |
| --- | --- | --- |
| Erreurs applicatives | Sentry | Regroupement, version concernée, tenant touché |
| Logs | Logs de l'hébergeur, avec masquage des données sensibles | Corrélation par identifiant d'incident, aucune donnée client en clair |
| Appels LLM | Langfuse cloud | Jetons, coût, latence, taux de sorties invalides, par profil et par tâche |
| Disponibilité | Sonde externe (Better Stack ou UptimeRobot) | Interface, API et réception des webhooks |
| Qualité de l'agent | Tableau de bord intégré au produit (F-34) | Taux de réparation, fausses corrections, temps moyen de correction, part des correctifs venant du catalogue, de la mémoire ou du LLM |
| Santé des connecteurs | Sondes actives | Jeton expiré, orchestrateur injoignable, avertissement au client avant qu'un incident passe inaperçu |

**Exploitation**

- Un seul canal d'alerte (Slack ou e-mail) et une page d'état publique simple.
- Alertes limitées à ce qui demande une action : plateforme injoignable, taux d'erreurs, budget LLM dépassé, échec de sauvegarde, échec d'un connecteur.
- Revue écrite après chaque incident de la plateforme, avec actions suivies jusqu'à leur fin.
- Accès du développeur aux données d'un client uniquement sur demande de celui-ci, limité dans le temps et journalisé.

**Support et réussite client**

- Documentation, guides par connecteur et assistant d'intégration guidé dans l'interface.
- Support par e-mail avec réponse sous 2 jours ouvrés ; un assistant de documentation traite les questions courantes.
- Revue des indicateurs avec chaque client payant : réparations réussies, temps gagné, coûts LLM.

## 12. Tests et évaluation de l'agent

La qualité du produit se mesure sur un banc d'injection de pannes exécuté à chaque version, et sur des tests de sécurité qui bloquent la livraison en cas d'échec.

**Stratégie de tests**

| Niveau | Portée | Outils |
| --- | --- | --- |
| Unitaires | Règles du catalogue, analyse statique des correctifs, masquage des données | pytest, Vitest |
| Intégration | Connecteurs contre des API simulées fidèles (Airflow, Prefect, Dagster, dbt Cloud, GitHub) ; base PostgreSQL réelle ; workflows Inngest | pytest |
| Essai réel | Airflow, entrepôt PostgreSQL et dbt en conteneurs, dépôt GitHub réel : de la panne à la Pull Request fusionnée et vérifiée (F-44) | Docker Compose |
| Contrat d'API | Compatibilité de l'API publique entre versions | Schémathesis, comparaison OpenAPI |
| Bout en bout | Parcours complet : échec, diagnostic, validation, relance, retour arrière | Playwright |
| Sécurité | Isolation entre tenants, injection de prompt, évasion de sandbox, contrôle des droits | Suite dédiée en intégration continue |
| Charge | Pic d'échecs, files, sandbox | k6 |
| Résilience | Panne d'un connecteur, d'un fournisseur LLM, de la base | Simulation de panne dans les tests d'intégration |

**Banc d'injection de pannes.** Une bibliothèque de pannes injectées dans des pipelines synthétiques, avec la sortie attendue connue pour chacune. Elle compte au moins 120 pannes : six catégories (schéma, format de date, format de nombre, valeurs aberrantes ou nulles, doublons, encodage) de 20 pannes chacune, en trois niveaux de difficulté. Un sous-ensemble reste secret, hors des exemples et des prompts, pour détecter le sur-apprentissage. Le banc s'exécute pour chaque nouvelle version de l'agent et pour chaque profil LLM, ce qui permet de comparer des modèles. Le client peut aussi le lancer sur ses propres pipelines de test (F-36).

**Métriques et cibles** (propositions, à ajuster après les premières mesures)

| Métrique | Définition | Cible |
| --- | --- | --- |
| Taux de réparation réussie | Pannes corrigées : le pipeline repasse et la sortie correspond à la sortie attendue | 70 % ou plus |
| Diagnostic correct | Catégorie et cause exactes | 90 % ou plus |
| Fausses corrections | Correctif qui passe les tests mais produit une sortie fausse (ligne perdue, sens modifié) | 2 % ou moins |
| Temps moyen de correction | De l'échec à la demande de validation | Moins de 5 minutes |
| Taux d'escalade | Pannes laissées à l'humain après trois tentatives | Suivi, sans cible |
| Répartition des origines | Part des correctifs issus du catalogue, de la mémoire, du LLM | Suivi : la part du LLM doit baisser avec le temps |
| Coût par réparation | Jetons et calcul de la sandbox | Suivi par profil LLM |
| Sorties invalides | Réponses du modèle hors du schéma imposé | 1 % ou moins |
| Apport des agents spécialisés | Taux de réparation, fausses corrections et coût, agent activé ou non, sur les mêmes pannes | Suivi : un agent qui n'améliore rien reste désactivé |

**Barrières de qualité.** Une version ne part pas en production si le taux de réparation baisse de plus de deux points, si les fausses corrections dépassent 2 %, ou si un test de sécurité échoue. Les résultats sont archivés par version pour suivre l'évolution.

**Banc d'essai réel.** Le dépôt `pipeline-etl` complète le banc synthétique : six pannes réalistes (colonne renommée, valeurs nulles, doublons, format de date, séparateur de milliers, valeur hors limite) injectées dans un vrai projet dbt, chaque correctif proposé étant rejoué avec le vrai dbt sur PostgreSQL.

**Recette.** Une bêta fermée avec trois à cinq clients pilotes précède l'ouverture commerciale. Les critères de passage (go / no-go) sont : métriques du banc atteintes, zéro écriture non validée constatée, test d'intrusion sans faille critique, restauration de sauvegarde réussie, et deux clients bêta qui valident le parcours sur leurs pipelines réels.

## 13. Feuille de route

Le lancement commercial intervient après quatre phases dont chacune se ferme par une barrière de qualité ; une cinquième phase, déclenchée par les demandes de clients réels, élargit ensuite l'offre.

&#91;embedded content: feuille de route · 5 phases, 4 barrières de qualité\]

Chaque barrière reprend un critère déjà défini dans ce document : l'isolation entre tenants (chapitre 8), les cibles du banc de pannes et le go / no-go (chapitre 12), les objectifs de service (chapitre 9). L'ordre des phases est ferme ; le projet est conduit par un seul développeur assisté par l'IA, et le calendrier se fixera selon sa disponibilité.

## 14. Risques et mesures d'atténuation

Les deux risques qui décident du succès sont la confiance des clients envers un agent qui touche à leur code, et les fausses corrections qui passent les tests. Les mesures du produit visent d'abord ces deux-là.

| Risque | Probabilité | Impact | Mesures |
| --- | --- | --- | --- |
| Fausse correction qui passe les tests | Moyenne | Élevé | Comparaison à une sortie attendue dans le banc, double validation si fort impact, rayon d'impact affiché, retour arrière automatique ; relecteur et analyste de données (facultatifs) |
| Méfiance des clients envers un agent qui modifie du code | Élevée | Élevé | Pull Request uniquement, niveau 1 par défaut, preuve de test jointe, journal d'audit, période d'observation au niveau 0 |
| Faille de sécurité dans du code généré par l'IA | Moyenne | Critique | Tests d'isolation bloquants, Semgrep et Dependabot à chaque Pull Request, relecture ligne par ligne des changements sensibles, test d'intrusion externe avant le premier client payant |
| Qualité très variable selon le modèle choisi par le client | Élevée | Moyen | Test de capacités et score à l'enregistrement, recommandations de modèles, chaîne de repli, mode déterministe |
| Coût LLM imprévisible pour le client | Moyenne | Moyen | Budgets et plafonds, alertes à 80 %, coupure automatique, estimation affichée avant activation ; agents spécialisés désactivés par défaut, leurs jetons comptés dans le budget de l'incident |
| Pipelines très hétérogènes (code maison, conventions propres) | Élevée | Élevé | Périmètre limité à Python, SQL et dbt, webhook générique, mesure de la couverture réelle dès la bêta |
| Fuite ou mélange de données entre clients | Faible | Critique | Chapitre 8 : Row-Level Security, clés par tenant, tests d'isolation bloquants |
| Évasion de la sandbox | Faible | Critique | Sandbox managée sans réseau, analyse statique du correctif, fournisseur remplaçable ; conteneurs auto-gérés seulement si nécessaire |
| Dépendance à une seule personne (indisponibilité, continuité) | Moyenne | Élevé | Infrastructure et configuration décrites dans le dépôt, documentation à jour, services managés, export régulier des données, procédure de reprise écrite |
| Dépendance à des services managés (prix, arrêt d'un service) | Moyenne | Moyen | Sandbox et workflows derrière des interfaces internes, alternatives identifiées au chapitre 6 |
| Périmètre trop large pour un développeur seul | Élevée | Élevé | Priorités MVP, Ensuite, Plus tard ; une seule tranche verticale d'abord ; extensions déclenchées par des demandes de clients réels |
| Charge de conformité qui retarde le lancement | Moyenne | Moyen | Politiques écrites dès le départ ; certification engagée seulement quand un client l'exige |
| Changement d'API d'un orchestrateur ou d'un fournisseur | Moyenne | Moyen | Connecteurs isolés, tests contre plusieurs versions, surveillance des annonces de dépréciation |
| Démarrage à froid de la mémoire d'incidents | Élevée | Faible | Catalogue de règles utile dès le premier jour, mémoire qui s'enrichit ensuite |
| Abus des inscriptions | Moyenne | Faible | Limites de débit, vérification de l'e-mail, détection des inscriptions multiples |

## 15. Versions 1.1 et 1.2 : périmètre figé, écarts et ajouts

La version 1 s'arrête au niveau livré le 8 novembre 2026. Les écarts ci-dessous sont des décisions prises en cours de réalisation ; le suivi détaillé est dans `AVANCEMENT.md`.

**Retiré ou réduit**

| Élément | Décision |
| --- | --- |
| GitLab et Bitbucket | Retirés : GitHub est le seul hébergeur Git |
| Double validation | Toujours disponible, mais désactivée par défaut : un seul validateur suffit |
| shadcn/ui | Non retenu : composants d'interface maison |
| pandas et Pandera dans la sandbox | Non retenus : DuckDB seul, modèles dbt traduits par sqlglot |

**Ajouté**

| Élément | Exigence |
| --- | --- |
| Choix du moteur de l'agent (graphe d'états ou LLM d'abord) | F-39 |
| Pause, relance et suppression des incidents, à l'unité ou par sélection | F-40 |
| Pannes de l'agent et correctifs sans Pull Request expliqués sur l'incident | F-41 |
| Modification des intégrations, création de pipeline depuis l'interface | F-42 |
| Démonstration locale en un clic et nettoyage | F-43 |
| Banc d'essai réel `pipeline-etl` (Airflow, PostgreSQL, dbt, pannes simulées) | F-44 |
| Serveurs de modèles locaux (Ollama, LM Studio) | Chapitre 5 |
| Installation et commandes sous Windows, sans make | Chapitre 6 |

**Reporté** (hors de la version 1, repris seulement à la demande de clients réels)

| Élément | Origine |
| --- | --- |
| Niveaux d'autonomie 2 (validation allégée) et 3 (auto-application) | F-26 |
| Boutons de décision dans Slack, notifications et décisions dans Teams | F-23, F-32 |
| Passerelle pour modèles privés dans le réseau du client | Chapitre 5 |
| Sources MySQL, Snowflake et BigQuery | F-07 |

**Version 1.2 du 7 décembre 2026 : système multi-agent**

Ajouts à la version 1, sans changement du comportement existant tant qu'ils ne sont pas activés. La stratégie de migration (principes, migrations de base, étapes, vérifications, retour arrière) est dans `docs/SYSTEME_MULTI_AGENT.md`.

| Élément | Exigence |
| --- | --- |
| Coordinateur et agents spécialisés, contrat commun (désactivés par défaut, jamais bloquants) | F-45 |
| Agent relecteur | F-46 |
| Correcteurs par catégorie | F-47 |
| Analyste de données | F-48 |
| Profils d'agent par pipeline | F-49 |
| Vérification de l'accès de l'agent aux dépôts | F-50 |
| Suppression d'un pipeline et de ce qui en dépend | F-42 |
| Cause réelle extraite derrière un échec générique de l'opérateur | F-09 |
| Nouvelles tâches LLM « Relecture » et « Analyse des données » | Chapitre 5 |
| Bibliothèque d'agents (CrewAI) non retenue | Chapitre 6 |

Reste ouvert : mesure de l'apport de chaque agent sur le banc (chapitre 12). Le choix des modèles par profil d'agent est livré (19/12/2026).

**Reste à faire avant l'ouverture commerciale** (exploitation, pas de nouvelle fonction)

- Essai avec une vraie clé E2B : la sandbox locale ne sert qu'en développement.
- Essai de la clé maître AWS KMS sur un vrai compte.
- Choix de l'hébergeur des workers (Fly.io, Railway ou Render), projets Supabase de préproduction et de production, déploiement.
- Mesures encore vides des barrières du chapitre 12 : sorties LLM invalides et temps moyen de correction, banc exécuté par profil LLM.
- Recette : test d'intrusion externe, restauration de sauvegarde, bêta fermée avec deux clients au moins.
