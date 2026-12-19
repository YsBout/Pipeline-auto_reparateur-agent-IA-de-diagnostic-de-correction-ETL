# Système multi-agent : stratégie de migration

Ce document décrit comment l'agent unique de réparation devient un système d'agents spécialisés,
sans perturber le projet existant. Il fixe les principes, le contrat commun des agents, la
migration des données, l'ordre des changements et la façon de revenir en arrière.

Suivi des étapes livrées : `AVANCEMENT.md`. État : les cinq étapes sont livrées (fondations, relecteur, correcteurs par catégorie, analyste de données, profils d'agent par pipeline).

## 1. Point de départ

Aujourd'hui, un seul agent traite chaque incident. C'est un graphe d'étapes exécuté par la
fonction Inngest `handle-incident` (`apps/worker/src/autorepair_worker/functions.py`) :

1. **Qualifier** la panne (`agent/qualify.py`, `agent/diagnosis.py`) : règles d'abord, LLM en renfort.
2. **Mémoire** : retrouver un correctif déjà validé pour une panne semblable (`agent/memory.py`).
3. **Corriger** (`agent/repair.py`) : catalogue de règles, correctif réutilisé ou proposition du
   LLM (`agent/assist.py`), jusqu'à 3 tentatives, avec le retour de la tentative précédente.
4. **Tester** en sandbox (`agent/verify.py`).
5. **Évaluer le risque et soumettre** la Pull Request à un humain (`agent/submit.py`).

Le LLM n'est pas un agent : c'est un outil appelé à certaines étapes, par tâche (`qualification`,
`fix_generation`, `explanation`, `embeddings`), avec un profil choisi par le tenant. Plusieurs
incidents sont déjà traités en parallèle : une exécution par incident.

## 2. Cible

Un **coordinateur** (le graphe actuel, qui garde la main sur l'ordre des étapes, les budgets et la
validation humaine) fait appel à des **agents spécialisés**, chacun avec un rôle, des consignes,
un format de réponse et un modèle LLM qui lui sont propres.

| Agent | Rôle | Tâche LLM | Intervient |
|---|---|---|---|
| Qualificateur | Classe la panne inconnue des règles | `qualification` (existe) | Étape 1 |
| Analyste de données | Confirme la cause sur l'échantillon masqué (valeur aberrante réelle, colonne vraiment renommée…) | `data_analysis` (nouvelle) | Entre les étapes 1 et 3 |
| Correcteur général | Propose un correctif quand le catalogue n'en a pas | `fix_generation` (existe) | Étape 3 |
| Correcteurs par catégorie | Spécialistes « format et types », « schéma et colonnes », « doublons et clés », aiguillés par la catégorie du diagnostic, avec repli sur le correcteur général | `fix_generation` (consignes propres à chaque catégorie) | Étape 3 |
| Relecteur | Relit le correctif du LLM avant la sandbox et le renvoie au correcteur avec ses remarques | `review` (nouvelle) | Étape 3, avant la sandbox |
| Explicateur | Explique le diagnostic en langage clair | `explanation` (existe) | Étape 1 |

Les étapes sans raisonnement (sandbox, évaluation du risque, Pull Request, relance, retour arrière)
restent des étapes classiques : elles ne deviennent pas des agents.

### Pas de bibliothèque d'agents (CrewAI, LangGraph…)

Décision : les agents sont construits sur la passerelle LLM existante (`llm/gateway.py`) et sur
Inngest. Une bibliothèque comme CrewAI ferait perdre :

- la reprise étape par étape d'Inngest (une « crew » s'exécute d'un bloc) ;
- la passerelle du tenant : clés chiffrées, masquage des colonnes sensibles, niveau d'envoi, refus
  des adresses internes, budget de jetons par incident, traces ;
- les réponses JSON strictes et vérifiées (citations présentes dans les données reçues) ;
- l'auditabilité : la délégation libre entre agents se trace et s'explique mal à un validateur ;
- la maîtrise des dépendances (`litellm` épinglé, télémétrie à couper, audit de sécurité).

Cette décision se réexamine seulement si un besoin réel apparaît que la passerelle ne couvre pas.

## 3. Principes (ce qui empêche la casse)

1. **On ajoute, on ne remplace rien.** Chaque agent est un nouveau module appelé à un endroit
   précis. Le catalogue, la mémoire, la sandbox et la soumission ne changent pas.
2. **Désactivé par défaut.** Chaque agent a son interrupteur dans la politique du tenant, à « non »
   à l'installation. Tant qu'aucun n'est activé, l'agent se comporte exactement comme avant.
3. **Repli sur le comportement actuel.** Pas de profil LLM affecté, réponse invalide, quota dépassé,
   budget atteint : l'agent spécialisé ne bloque jamais l'incident. Le coordinateur continue comme
   aujourd'hui, et la note de l'incident dit pourquoi l'agent n'a pas servi.
4. **Un agent ne peut qu'ajouter des exigences.** Il ne peut pas contourner le contrôle statique,
   la sandbox, les seuils de la politique ni la validation humaine.
5. **Le graphe Inngest ne change pas.** Inngest rejoue un incident en cours étape par étape d'après
   le nom des étapes : en ajouter ou en renommer pourrait casser les incidents démarrés avant une
   mise à jour. Les agents vivent à l'intérieur des étapes existantes (`qualifier`, `corriger-N`).
6. **Mêmes garde-fous pour tous** : jetons comptés dans le budget de l'incident, passage visible
   dans la chronologie, données envoyées selon le niveau d'envoi du profil et masquées.
7. **Une Pull Request par agent**, essayée puis fusionnée indépendamment des autres.

## 4. Contrat commun d'un agent spécialisé

Module `packages/core/src/autorepair_core/agent/specialists.py` :

- `Specialist` : clé (`reviewer`, `data_analyst`, `category_fixers`), libellé, tâche LLM.
- `SPECIALISTS` : le registre des agents connus.
- `enabled(policy, key)` : l'interrupteur, lu dans la politique du tenant.
- `consult(...)` : appel structuré à la passerelle pour un agent (consignes, données, schéma de
  réponse) ; renvoie la réponse validée, ou `None` avec le motif dans `trace` (agent désactivé,
  aucun profil, réponse invalide). C'est le seul chemin d'appel des agents : il applique le repli.

Chaque agent fournit en plus : ses consignes, son schéma de réponse (Pydantic), sa vérification des
citations quand il cite des données, et ses tests (activé, désactivé, en panne).

## 5. Migration des données

Une migration publiée ne se modifie plus : chaque changement est une nouvelle migration, qui ne
fait qu'ajouter.

| Migration | Contenu | Effet sur l'existant |
|---|---|---|
| `20261207000100_specialist_agents.sql` | Tâches LLM `review` et `data_analysis` acceptées dans `app.llm_assignments` ; colonne `app.tenant_policies.specialist_agents text[]` (défaut vide, valeurs limitées aux agents connus) | Aucun : les affectations existantes restent valides, la liste vide désactive tous les agents |
| `20261207000200_agent_profiles.sql` | Table `app.agent_profiles` (nom, moteur, agents spécialisés ; isolée par tenant, RLS) ; colonne `app.pipelines.agent_profile_id` (vide par défaut, remise à vide si le profil est supprimé) | Aucun : sans profil, un pipeline suit la politique du tenant |

Les migrations des étapes suivantes, s'il en faut, suivent le même modèle : élargir une contrainte,
ajouter une colonne avec une valeur par défaut neutre.

## 6. Étapes

Chaque étape est une Pull Request, fusionnée seulement après validation.

| # | Étape | Changement visible | Critère d'acceptation |
|---|---|---|---|
| 1 | **Fondations** : ce document, la migration, le contrat commun, le champ de politique | Aucun | `make check` vert ; tests du contrat ; politique par défaut sans agent ; aucun comportement modifié |
| 2 | **Relecteur** (`agent/review.py`) dans `corriger-N` : relit le correctif du LLM, le renvoie une fois au correcteur avec ses remarques, puis contrôle statique et sandbox comme aujourd'hui ; tâche « Relecture » dans « Qui répond », interrupteur dans Administration › Agent ; événement de chronologie | Oui, si activé | Désactivé : résultat identique à avant ; activé : approbation, reprise, panne du relecteur testées |
| 3 | **Correcteurs par catégorie** : consignes et exemples propres à chaque catégorie du diagnostic, repli sur le correcteur général | Oui, si activé | Même série de tests ; correcteur général inchangé pour les catégories non couvertes |
| 4 | **Analyste de données** (`agent/analysis.py`) dans `qualifier` : confirme ou corrige la cause sur l'échantillon masqué | Oui, si activé | Uniquement sur l'échantillon masqué ; jamais d'envoi brut sans confirmation ; mêmes tests |
| 5 | **Profils d'agent par pipeline** : choisir pour chaque pipeline les agents actifs et leurs modèles | Oui | Pipeline sans profil = réglages du tenant |

### Relecteur (étape 2), tel que livré

- Module `agent/review.py`, appelé dans `fix_step` (`agent/repair.py`) uniquement pour un correctif
  proposé par le LLM, quand l'agent `reviewer` est activé.
- Il reçoit le diagnostic, l'erreur et le diff du correctif, jamais l'échantillon de données.
- Verdict `approve` : le correctif poursuit vers la sandbox. Verdict `revise` : ses remarques sont
  renvoyées **une fois** au correcteur (« Relecteur : … » dans le retour de la tentative). Si la
  reprise échoue, le premier correctif poursuit : la sandbox reste le juge.
- Une remarque doit citer le correctif entre guillemets, mot pour mot ; une demande de reprise sans
  remarque vérifiable est ignorée.
- Événement d'audit `fix.reviewed` (verdict, remarques, reprise), affiché dans la chronologie de
  l'incident.
- Interface : tâche « Relecture » dans Intégrations › Modèles de langage ; interrupteur
  « Relecteur » dans Administration › Agent › Agents spécialisés.

### Correcteurs par catégorie (étape 3), tels que livrés

- Module `agent/category_fixers.py` : un spécialiste par catégorie connue du diagnostic (schéma,
  format, valeurs, doublons, encodage, contraintes), avec sa méthode (ce qu'il faut vérifier, la
  forme de correctif attendue, les pièges).
- Quand l'agent `category_fixers` est activé, la méthode du spécialiste s'ajoute aux consignes du
  correcteur général dans `assist.llm_fix`. Même tâche `fix_generation`, donc même modèle, même
  budget, mêmes contrôles (contrôle statique, relecteur, sandbox).
- Catégorie « inconnue » : correcteur général, comme avant.
- Le correctif garde la trace du spécialiste : note « Correcteur spécialisé : … » et paramètre
  `specialist`.
- Interface : interrupteur « Correcteurs par catégorie » dans Administration › Agent › Agents
  spécialisés.

### Analyste de données (étape 4), tel que livré

- Module `agent/analysis.py`, appelé dans `qualify_incident` (`agent/diagnosis.py`) après le
  diagnostic et avant son enregistrement, quand l'agent `data_analyst` est activé **et** qu'un
  échantillon de données a été reçu. Sans échantillon, il n'est pas consulté.
- Il reçoit le diagnostic, l'erreur et l'échantillon **masqué au plus** (jamais brut, même si le
  profil l'autorise).
- Il ne change jamais la catégorie du diagnostic. Verdict `confirmed` : confiance inchangée.
  Verdict `doubtful` : confiance ramenée à 0,5 au plus, ce qui renforce l'examen humain (seuil de
  soumission de la politique).
- Ses observations doivent citer des valeurs présentes dans les données reçues ; les autres sont
  écartées. Les observations retenues rejoignent les preuves du diagnostic (`analyse`), que le
  correcteur reçoit.
- Événement d'audit `incident.analyzed`, affiché dans la chronologie. Tâche « Analyse des
  données » dans Intégrations › Modèles de langage ; interrupteur dans Administration › Agent.

### Profils d'agent par pipeline (étape 5), tels que livrés

- Module `agent_profiles.py` : profils nommés (moteur `state_graph` ou `llm`, agents spécialisés
  actifs), créés, modifiés et supprimés dans Administration › Agent › Profils d'agent.
- Affectation sur la fiche de chaque pipeline (Réglages › Profil d'agent) ; « Réglages du tenant »
  par défaut.
- `policy_for_pipeline` : politique du tenant, avec le moteur et les agents spécialisés du profil
  du pipeline s'il en a un. Utilisée par les étapes « Qualifier » et « Corriger ». Le reste de la
  politique (seuils, budgets, conservation, validation) reste celui du tenant.
- Modèles par profil (livré le 19/12/2026, migration `20261219000100_agent_profile_models.sql`) :
  un profil peut choisir son modèle pour la qualification, l'analyse des données, la génération
  de correctif, la relecture et les explications. Ses modèles passent d'abord ; la chaîne du
  tenant reste en repli (`chain_for`, `Gateway.for_agent_profile`). Les embeddings ne se
  choisissent pas par profil : la mémoire d'incidents compare des vecteurs d'un seul modèle.
- API : `GET/POST /tenants/{id}/agent-profiles`, `PUT/DELETE /tenants/{id}/agent-profiles/{id}`,
  `PUT /tenants/{id}/pipelines/{id}/agent-profile` (gestion des politiques). Profils inclus dans
  l'export des données du tenant.

## 7. Vérification à chaque étape

1. `make check` sur `main` avant de commencer, pour avoir un point de départ vert.
2. Nouvelle migration testée sur une base vide et sur une base déjà remplie.
3. Test « agent désactivé : résultat identique à avant » sur le parcours complet d'un incident.
4. Tests de panne de l'agent : sans profil, réponse invalide, budget atteint.
5. `make gen-api` après un changement d'API, typecheck et lint du web, capture d'écran clair et sombre.
6. `make check` complet, puis Pull Request à part, fusionnée sur demande.

## 8. Retour arrière

- **Immédiat** : désactiver l'agent dans Administration. Aucun déploiement.
- **Complet** : annuler la Pull Request de l'agent. Les migrations ne font qu'ajouter : l'ancien
  code fonctionne avec la nouvelle base.

## 9. Ce que la stratégie ne garantit pas

Elle garantit qu'un agent désactivé ne change rien et qu'un agent en panne ne bloque jamais un
incident. Elle ne garantit pas qu'un agent améliore les correctifs : cela dépend du modèle choisi,
et se mesure sur les scénarios de Pipeline-ETL (taux de correctifs testés avec succès, jetons par
incident, avant et après activation).
