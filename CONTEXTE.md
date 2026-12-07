# Contexte du projet — Pipeline auto-réparateur (SaaS)

> Synthèse du [cahier des charges](./Cahier%20des%20charges%20—%20Pipeline%20auto-réparateur%20(SaaS).md) (23/10/2026, @KiraDV).
> Ce fichier sert de point d'entrée rapide (pour un humain ou un assistant de code). En cas de doute, le cahier des charges fait foi.

## 1. En une phrase

Une plateforme SaaS multi-clients qui **détecte** la panne d'un pipeline ETL, **diagnostique** sa cause, **propose un correctif testé en sandbox** et le **soumet à validation humaine** sous forme de Pull Request — sans jamais écrire en production sans accord.

**Problème adressé :** un pipeline casse (schéma modifié, format de date, valeurs aberrantes…) ; un ingénieur passe des heures à lire les logs, corriger et relancer, ce qui retarde les rapports en aval.

## 2. Principes non négociables

| Principe | Conséquence concrète |
| --- | --- |
| Sécurité d'abord | Aucun accès en écriture à la production. L'agent propose, prouve par un test, un humain décide. |
| Déterministe d'abord | Catalogue de règles connues essayé **avant** tout appel LLM. |
| LLM agnostique | Aucun fournisseur imposé ; le client apporte sa clé (BYOK), son modèle et son endpoint. Sans LLM, le produit fonctionne en mode déterministe. |
| Configuration côté client | Connecteurs, LLM, autonomie, seuils, notifications, masquage : réglés par le tenant (UI ou API). |
| Isolation par tenant | Données, secrets, mémoire et exécutions jamais partagés (RLS PostgreSQL, clé de chiffrement par tenant). |
| Traçabilité totale | Tout est journalisé et rejouable (journal d'audit en ajout seul, empreinte chaînée). |
| Correctif = code | Le dépôt Git du pipeline est connecté ; les correctifs sont livrés en **branche + Pull Request**, jamais en modification directe. |

## 3. Périmètre V1

| | Inclus | Exclu |
| --- | --- | --- |
| Pannes | Schéma (renommage, ajout, suppression, type), format date/nombre, nulls/aberrantes, doublons, encodage, contrainte | Infrastructure (cluster, réseau, quotas) |
| Pipelines | Batch Python, SQL, dbt, versionnés dans Git | Streaming (Kafka, Flink) |
| Orchestrateurs | Airflow, Prefect, Dagster, dbt Cloud/Core, webhook générique | Pilotage complet de l'orchestrateur |
| Validation | Web, PR GitHub, Slack, Teams, e-mail | Application sans trace d'audit |

**MVP réel (premier client payant) :** Airflow + webhook générique, GitHub, PostgreSQL et fichiers en lecture seule, validation web + e-mail, niveaux d'autonomie 0 et 1.

## 4. Contraintes de conduite du projet

- **Un seul développeur assisté par l'IA** → services managés partout, le moins de composants possible.
- Exigences classées en trois vagues : **MVP**, **Ensuite** (après retours pilotes), **Plus tard** (sur demande client réelle).
- Monodépôt, `uv` pour Python, `pnpm` pour le web.
- PR obligatoire même seul ; tests d'isolation tenant, agent et sandbox **bloquants** en CI.
- Hébergement : une seule région UE au lancement.

## 5. L'agent IA — graphe d'états en 7 étapes

| # | Étape | Sortie | LLM |
| --- | --- | --- | --- |
| 1 | Détecter | Incident créé, logs et contexte attachés | Non |
| 2 | Qualifier | Catégorie + signature normalisée | Seulement si cas inconnu |
| 3 | Chercher en mémoire | Correctifs passés similaires | Non (embeddings) |
| 4 | Corriger | Règle du catalogue, réutilisation ou diff généré | Seulement si aucune règle |
| 5 | Tester | Rapport de preuve (sandbox) | Non |
| 6 | Évaluer le risque | Score de confiance + rayon d'impact | Non |
| 7 | Soumettre | PR + demande de validation | Non |

- Échec du test (5) → retour à 4 avec l'erreur en contexte. **Max 3 tentatives** ou budget épuisé → escalade humaine.
- Chaque étape : testable seule, budget temps/coût, résultat écrit en base. État durable dans Inngest.

**Système multi-agent (v1.2, F-45 à F-49)** : le graphe est le coordinateur ; il consulte des agents spécialisés, **désactivés par défaut et jamais bloquants** : analyste de données (étape 2, confirme ou met en doute la cause sur l'échantillon masqué), correcteurs par catégorie (étape 4, méthode propre au type de panne), relecteur (étape 4, avant la sandbox). Profils d'agent par pipeline (moteur + agents actifs). Pas de bibliothèque d'agents (CrewAI écarté). Détail : `docs/SYSTEME_MULTI_AGENT.md`.

**Niveaux d'autonomie (par pipeline)** : 0 Observation · 1 Suggestion (**défaut**) · 2 Validation allégée · 3 Auto-application (règles du catalogue uniquement, confiance > seuil, rayon d'impact < limite, désactivé par défaut).

**Garde-fous :** outils en liste blanche (lecture seule + sandbox) ; logs/données traités comme non fiables (anti-injection de prompt) ; sorties en schéma strict ; analyse statique du correctif (pas de réseau, FS hors dossier, sous-processus, secrets) ; budgets ; retour arrière ; arrêt d'urgence par tenant et par pipeline.

## 6. LLM côté client

- Abstraction unique : **LiteLLM** (bibliothèque, versions épinglées).
- Fournisseurs : API directes (OpenAI, Anthropic, Gemini, Mistral, Cohere), cloud d'entreprise (Azure OpenAI, Bedrock, Vertex), agrégateurs (OpenRouter), endpoints compatibles OpenAI (vLLM, Ollama…).
- **Profils LLM** : fournisseur/URL, modèle, secret chiffré (jamais réaffiché), paramètres, plafonds, confidentialité.
- **Affectation par tâche** : qualification, analyse des données, génération de correctif, relecture, explications, embeddings + chaîne de repli.
- Vérification à l'enregistrement : connexion, sortie structurée, contexte, latence, score indicatif sur un jeu de pannes.
- **Niveaux d'envoi** : 1 métadonnées seules · 2 échantillon masqué (**défaut**) · 3 échantillon brut (confirmation admin).
- Coûts : payés par le client directement à son fournisseur, zéro marge, alerte 80 %, coupure 100 % avec repli/déterministe, rétention zéro possible.
- Changement de modèle d'embeddings → réindexation en tâche de fond.

## 7. Stack technique retenue

| Couche | Choix |
| --- | --- |
| Interface | Next.js (React, TS), Tailwind, shadcn/ui — Vercel |
| API | FastAPI (Python 3.12), Pydantic, OpenAPI + client TS généré |
| Base / Auth / Stockage / Vecteurs | Supabase (PostgreSQL + RLS, pgvector, Storage, Auth) |
| Workflows durables | Inngest |
| Agent | Graphe d'états Python typé, boucle bornée, coordinateur d'agents spécialisés (pas LangGraph, pas CrewAI) |
| Passerelle LLM / traces | LiteLLM / Langfuse cloud |
| Sandbox | E2B ou Modal (sans réseau, instance neuve par exécution) ; DuckDB, pandas, Pandera dedans |
| Connecteurs | Un module Python par système |
| Secrets | Chiffrement applicatif via KMS, une clé par tenant |
| Erreurs / logs | Sentry + logs de l'hébergeur |
| Workers | Fly.io, Railway ou Render |
| Notifications | Resend ou Postmark, puis Slack/Teams |
| CI | GitHub Actions, Semgrep, Dependabot |

Architecture en 5 plans : expérience, contrôle, exécution de l'agent (isolée, sans accès direct aux bases clients), données, plateforme.

## 8. Modèle de données (entités principales)

Tenant/utilisateur/rôle · Connecteur · Pipeline · Exécution (90 j) · Incident (24 mois) · Diagnostic · Correctif · Rapport de test · Validation (5 ans) · Mémoire d'incident · Profil LLM · Appel LLM (30 j ou zéro) · Politique · Profil d'agent · Événement d'audit (5 ans, chaîné, export WORM).

États d'un incident : `ouvert → diagnostiqué → en validation → résolu | rejeté`.

## 9. Rôles

Propriétaire · Administrateur · Validateur · Lecteur · Auditeur · Compte de service · Administrateur éditeur (sans accès aux données ni secrets clients).
Règles : « quatre yeux » optionnel, double validation pour fort impact, ré-authentification pour les actions sensibles.

## 10. Cibles clés

| Domaine | Cible |
| --- | --- |
| Disponibilité | 99,5 %/mois |
| Création d'incident | < 5 s |
| Diagnostic déterministe | < 60 s |
| Diagnostic + correctif LLM | 95 % < 5 min |
| Sandbox | démarrage < 5 s ; 100 000 lignes / 50 Mo / 10 min |
| RPO / RTO | 1 h / 4 h |
| Écriture prod sans validation | **Zéro** |
| Taux de réparation (banc) | ≥ 70 % |
| Diagnostic correct | ≥ 90 % |
| Fausses corrections | ≤ 2 % |
| Sorties LLM invalides | ≤ 1 % |
| Langues | FR + EN |

**Banc d'injection de pannes :** ≥ 120 pannes (6 catégories × 20, 3 niveaux), sous-ensemble secret. Barrière : pas de mise en prod si réparation −2 pts, fausses corrections > 2 % ou test de sécurité en échec.

## 11. Risques principaux

1. **Fausse correction qui passe les tests** → sortie attendue dans le banc, rayon d'impact, double validation, retour arrière.
2. **Méfiance envers un agent qui modifie du code** → PR uniquement, niveau 1 par défaut, preuve jointe, audit.
3. **Périmètre trop large pour un développeur seul** → vagues MVP/Ensuite/Plus tard, une tranche verticale d'abord.

## 12. Points à clarifier dans le cahier des charges

- Chapitre 12 (tests d'intégration) cite **Temporal** alors que le chapitre 6 retient **Inngest** pour les workflows.
- Les schémas intégrés (architecture, ch. 6 ; feuille de route, ch. 13) ne sont pas lisibles dans le Markdown : le détail des 5 phases n'est pas disponible en texte.
- Choix encore ouverts : E2B vs Modal, Fly.io vs Railway vs Render, Resend vs Postmark.
- La facturation (plans, abonnements, paiement) a été retirée du périmètre et du cahier des charges.
