# Guide d'installation

Ce guide installe le pipeline auto-réparateur sur un poste de développement, puis explique comment brancher les intégrations et préparer un environnement de préproduction. Le cahier des charges impose des données synthétiques en développement et en préproduction : n'y chargez jamais de données clients.

## 1. Vue d'ensemble

| Service | Rôle | Adresse locale |
| --- | --- | --- |
| API (`apps/api`) | API REST `/v1`, documentation interactive | http://127.0.0.1:8000/docs |
| Worker (`apps/worker`) | Étapes de l'agent, tâches planifiées (fonctions Inngest) | http://127.0.0.1:8001 |
| Inngest (serveur local) | Orchestration durable des étapes, tableau de bord | http://127.0.0.1:8288 |
| Interface (`apps/web`) | Next.js : validation, incidents, administration, intégrations | http://localhost:3000 |
| Supabase local | PostgreSQL (RLS, pgvector), Auth | API 54321, base 54322, Studio 54323 |
| Boîte mail de test | E-mails envoyés en local (liens de connexion) | http://127.0.0.1:54324 |

## 2. Prérequis

Le script d'installation installe lui-même ce qui manque ; il suffit d'avoir `bash` et `curl` (ou `wget`), présents partout.

| Outil | Version | Si absent |
| --- | --- | --- |
| uv | 0.9 ou plus (installe Python 3.12) | installé par l'installateur officiel dans `~/.local/bin` ; une version trop ancienne est mise à jour (`uv self update`) |
| Node.js | 22 ou plus | dernière 22.x de nodejs.org, **somme SHA-256 vérifiée**, extraite dans `~/.local/share/autorepair` ; un Node.js plus ancien du système reste en place |
| pnpm | celle de `package.json` (10.28) | activé par corepack dans `~/.local/bin`, sinon `npm install --prefix ~/.local` |
| Docker | récent, démarré | jamais installé par le script (droits d'administrateur) : la commande à lancer est affichée ; sinon `--no-db`. Sous macOS, Docker Desktop arrêté est démarré |
| git | — | simple avertissement : il n'est pas nécessaire à l'installation |

Tout reste dans le dossier de l'utilisateur : ni `sudo`, ni paquet du système. Si `~/.local/bin` n'était pas dans le `PATH`, une ligne repérée par un commentaire `# autorepair` est ajoutée une seule fois au profil du shell (`~/.bashrc`, `~/.zshrc`, `~/.bash_profile` sous macOS, sinon `~/.profile`) ; pour désinstaller, supprimer cette ligne, `~/.local/share/autorepair` et les liens `node`, `npm`, `npx`, `corepack`, `pnpm` de `~/.local/bin`.

```bash
scripts/install.sh --dry-run     # ce qui serait installé, sans rien modifier
scripts/install.sh --check       # vérifier seulement
scripts/install.sh --no-install  # échouer plutôt qu'installer un prérequis manquant
```

## 3. Installation rapide (Linux, macOS, WSL)

```bash
git clone https://github.com/KIRaDV777/Pipeline-auto-r-parateur-agent-IA-de-diagnostic-et-de-correction-d-ETL.git
cd Pipeline-auto-r-parateur-agent-IA-de-diagnostic-et-de-correction-d-ETL
scripts/install.sh
uv run python scripts/dev.py
```

Le script :

1. vérifie les prérequis et installe ceux qui manquent (section 2) ;
2. installe les dépendances Python (`uv sync`) et JavaScript (`pnpm install`) ;
3. crée `.env` depuis `.env.example`, avec une clé maître des secrets et un secret de signature générés localement ;
4. démarre Supabase local, ce qui applique les migrations et les données de développement au premier démarrage, et reporte ses clés dans `.env` ;
5. écrit `apps/web/.env.local`, car Next.js ne lit pas le `.env` de la racine ;
6. vérifie que la configuration se lit.

On peut le relancer sans risque : il ne remplace jamais une valeur déjà renseignée et n'efface jamais la base. Avec un PostgreSQL fourni à part, utiliser `scripts/install.sh --no-db`.

`uv run python scripts/dev.py` lance les quatre services dans le même terminal, chaque ligne préfixée du service qui l'écrit ; Ctrl+C arrête tout.

## 3 bis. Installation sous Windows

Rien à installer à la main : ni bash, ni `openssl`. Le script installe ce qui manque par winget, présent sur Windows 10 et 11.

1. Installer [Git pour Windows](https://git-scm.com/download/win) (ou `winget install Git.Git`).
2. Cloner le dépôt **dans un dossier court**. Les dépendances JavaScript créent des chemins profonds, et Windows limite les chemins à 260 caractères :
   ```powershell
   git config --global core.longpaths true
   git clone https://github.com/KIRaDV777/Pipeline-auto-r-parateur-agent-IA-de-diagnostic-et-de-correction-d-ETL.git C:\dev\autorepair
   cd C:\dev\autorepair
   ```
3. Double-cliquer sur **`install.cmd`**, ou lancer dans PowerShell :
   ```powershell
   scripts\autorepair.ps1 install
   ```
   Ce qui manque est installé par winget : uv, Node.js LTS, pnpm (corepack, sinon npm), Git et Docker Desktop (sauf avec `-NoDb`). Sans winget, uv vient de son installateur officiel et Node.js de l'archive de nodejs.org, vérifiée par SHA-256 et extraite dans `%LOCALAPPDATA%\autorepair`, sans droits d'administrateur ; le dossier est ajouté au `PATH` de l'utilisateur. Docker Desktop arrêté est démarré. S'il vient d'être installé, redémarrez la session, ouvrez-le une première fois, puis relancez `install.cmd`.

   `-DryRun` montre ce qui serait installé sans rien modifier ; `-NoInstall` échoue au lieu d'installer. L'ancien `-InstallPrereqs` reste accepté.
4. Double-cliquer sur **`dev.cmd`** (ou `scripts\autorepair.ps1 dev`) pour lancer les services, puis ouvrir http://localhost:3000.

| Commande Windows | Rôle |
| --- | --- |
| `scripts\autorepair.ps1 install` (`-NoDb` sans Supabase local) | installation |
| `dev.cmd` ou `scripts\autorepair.ps1 dev` | lance les services (applique aussi les migrations en attente) |
| `scripts\autorepair.ps1 check` | lint, types et tests, comme la CI |
| `scripts\autorepair.ps1 test`, `lint`, `typecheck`, `format` | un contrôle à la fois |
| `scripts\autorepair.ps1 gen-api` | régénère le schéma OpenAPI et le client TypeScript |
| `scripts\autorepair.ps1 bench` | banc d'injection de pannes |
| `scripts\autorepair.ps1 simulate -Email vous@exemple.fr` | simulation locale d'une panne |
| `scripts\autorepair.ps1 github-app` | crée l'App GitHub et remplit `.env` |
| `scripts\autorepair.ps1 db-start`, `db-stop`, `db-reset` | Supabase local |
| `scripts\autorepair.ps1 db-migrate` | applique les migrations en attente, sans rien effacer |

Si PowerShell refuse d'exécuter le script (« l'exécution de scripts est désactivée »), passer par `install.cmd` et `dev.cmd`, qui le lancent sans changer la politique du poste. Ou bien, une fois pour toutes : `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

Alternative : sous WSL 2 (Ubuntu), suivre la section 3 telle quelle. Docker Desktop doit alors avoir l'intégration WSL activée.

La CI installe le projet par ce script sur un Windows réel (Windows PowerShell 5.1) à chaque Pull Request.

## 4. Installation pas à pas

Pour faire les mêmes étapes à la main :

```bash
uv sync && pnpm install          # dépendances
uv run python scripts/configure.py  # .env avec secrets locaux générés
pnpm supabase start               # Supabase local (Docker)
pnpm supabase status -o env       # clés à reporter dans .env
```

Dans `.env`, renseigner `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_JWT_SECRET` et `NEXT_PUBLIC_SUPABASE_ANON_KEY` (la clé « anon »). Puis créer `apps/web/.env.local` :

```bash
NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
NEXT_PUBLIC_SUPABASE_URL=http://127.0.0.1:54321
NEXT_PUBLIC_SUPABASE_ANON_KEY=<clé anon>
```

Lancer les services, tous ensemble : `dev.cmd` sous Windows, `uv run python scripts/dev.py` ailleurs. Pour reporter les clés de Supabase local sans le script : `uv run python scripts/configure.py --from-supabase`.

## 5. Premier parcours

Pour voir l'agent réparer une vraie panne sans aucun compte externe : bouton **« Lancer une démo »** du tableau de bord. Il crée une base « client » locale, la relie au tenant comme source, fait échouer un pipeline dbt et ouvre l'incident pour suivre la réparation en direct. Détails et variante en ligne de commande : [SIMULATION.md](SIMULATION.md).

1. Ouvrir http://localhost:3000 et demander un lien de connexion. Le lien arrive dans la boîte mail de test (http://127.0.0.1:54324).
2. Créer le premier tenant : vous en devenez propriétaire. Le **Tableau de bord** propose alors trois premiers pas : brancher le dépôt, relier l'orchestrateur, inviter les validateurs.
3. Dans **Administration › Équipe et rôles**, inviter les validateurs. Dans **Intégrations › Dépôts Git**, brancher le dépôt (section 6), puis, dans **Intégrations › Orchestrateurs et sources**, choisir l'hébergeur et le dépôt de chaque pipeline.
   Les limites de l'agent se règlent dans **Administration › Politique** : plafond de jetons LLM par incident (200 000 par défaut, vide pour aucun), durée maximale de travail par incident (30 minutes) et délai de rappel des validateurs quand un correctif soumis attend une décision (24 heures, trois rappels au plus, vide pour aucun). Au-delà d'une limite, l'agent s'arrête et confie l'incident à un humain, avec le motif.
   Le **moteur de l'agent** se choisit en tête du même formulaire : *graphe d'états* (par défaut : règles, catalogue et mémoire d'abord, LLM pour l'inconnu) ou *LLM d'abord* (le modèle qualifie et propose, règles et catalogue en repli ; un profil LLM actif est nécessaire).
   Si une étape de la réparation tombe en panne (sandbox, dépôt, modèle, GitHub), l'étape et le message s'affichent en rouge sur la page de l'incident et en tête de la **File de validation**, sous « Réparations en panne ». L'agent réessaie seul ; le message disparaît quand l'étape réussit. Sur la page de l'incident, **Mettre l'agent en pause** arrête l'agent sur cet incident seul ; **Relancer l'agent** (ou **Reprendre**) lève la pause, efface la panne notée et reprend la réparation là où elle s'était arrêtée.
   **Supprimer l'incident** (administrateur, en haut de sa page) efface son diagnostic, ses correctifs et leurs rapports ; les runs, la mémoire des correctifs validés et le journal d'audit restent. Refusé tant qu'un correctif attend une décision ou sa vérification. Plusieurs à la fois : cocher les incidents dans la liste **Incidents**, puis **Supprimer la sélection** ; ceux qui ne peuvent pas l'être sont gardés, avec la raison.
   Un seul validateur suffit par défaut ; la double validation se règle dans **Administration › Politique** (« Deux validateurs à partir du risque »).
4. Créer un compte de service portant `events:ingest` et sa clé (affichée une seule fois) :
   `POST /v1/tenants/{id}/service-accounts`, puis `POST /v1/tenants/{id}/service-accounts/{sa}/keys`.
5. Envoyer un échec de test :

```bash
curl -X POST http://127.0.0.1:8000/v1/events/runs \
  -H "Authorization: Bearer ark_…" -H 'content-type: application/json' \
  -d '{"pipeline": {"external_id": "orders_daily", "orchestrator": "dbt"},
       "run": {"external_id": "essai-1"},
       "logs": "Database Error in model fct_orders\n  column \"amount_eur\" does not exist"}'
```

L'incident apparaît dans **Incidents** et sur le **Tableau de bord**, avec sa catégorie, sa cause et sa confiance. Une fois le dépôt branché, un correctif testé en sandbox arrive dans la **File de validation** et en Pull Request : la cause, le diff, la preuve de test et le rayon d'impact s'y lisent avant d'approuver ou de rejeter.

**Repères de l'interface.**

- Navigation à gauche : *Pilotage* (tableau de bord, file de validation, incidents) et *Configuration* (intégrations, administration, selon vos permissions). Sur mobile, le menu s'ouvre par le bouton en haut à gauche.
- Intégrations et Administration sont organisées en onglets, chacun avec sa propre adresse : un lien comme `http://localhost:3000/integrations#llm` ou `/admin#team` ouvre directement le bon onglet.
- Le tableau de bord se rafraîchit seul chaque minute, sur 7, 30 ou 90 jours, et compare les indicateurs aux objectifs du cahier des charges (réparation ≥ 70 %, fausses corrections ≤ 2 %).
- Le thème (clair, sombre ou celui du système) et la langue (FR, EN) se choisissent en haut à droite ; ils sont retenus par le navigateur.

Sans hébergeur Git, en développement, `DEV_WORKSPACES_DIR` désigne un dossier de dépôts locaux, et le champ `repository` du pipeline en désigne un sous-dossier. L'agent ne modifie jamais ces fichiers : il ne fait que proposer.

## 6. Intégrations

Toutes sont facultatives en développement. Les secrets des clients (jetons, clés LLM, mots de passe des sources) sont saisis dans l'interface et rangés chiffrés au coffre du tenant, jamais dans `.env`.

Chaque connecteur, profil LLM et canal de notification se modifie depuis **Intégrations** (bouton « Modifier ») : nom, adresse, réglages, destinataires. Le secret n'est jamais réaffiché ; laissé vide, il est gardé, et un nouveau le remplace. Changer le fournisseur, le modèle, l'adresse ou la clé d'un profil LLM le désactive jusqu'à une nouvelle vérification ; un connecteur modifié repasse en santé « inconnue » jusqu'à sa prochaine sonde.

### GitHub (application installée)

GitHub est le seul hébergeur Git pris en charge. L'App se crée en un clic :

```powershell
scripts\autorepair.ps1 github-app                       # votre compte
scripts\autorepair.ps1 github-app -Org mon-organisation  # une organisation
```

Le navigateur s'ouvre sur GitHub avec tous les réglages préremplis : permissions **Contents** et **Pull requests** en écriture, autorisation OAuth à l'installation, URL de retour `{APP_URL}/git/github/callback`. Cliquez sur **Create GitHub App** : le script écrit dans `.env` l'identifiant, le nom court, la clé privée, les identifiants OAuth et le secret du webhook. Redémarrez les services, puis, dans **Intégrations › Dépôts Git**, cliquez sur « Connecter GitHub » et installez l'App sur le seul dépôt du pipeline. La carte GitHub affiche ensuite le compte connecté et les dépôts ouverts à l'App ; **Gérer sur GitHub** permet d'en ajouter ou d'en retirer, **Déconnecter** détache l'installation du tenant (l'App reste installée chez GitHub tant qu'elle n'y est pas désinstallée).

Sans adresse publique, l'App est créée sans webhook : GitHub refuse une adresse `localhost`, même inactive. Les décisions prises dans l'interface n'en ont pas besoin ; seules la fusion ou la fermeture faites directement sur GitHub remontent par le webhook. Avec une adresse publique : `uv run python scripts/github_app.py --webhook-url {API}/v1/webhooks/github`. Création à la main, si besoin : [SIMULATION.md](SIMULATION.md), section 6.2.

### Orchestrateur et sources

- **Airflow** : connecteur dans **Intégrations › Orchestrateurs et sources** (URL, API v1 ou v2, mot de passe ou jeton). Les runs sont scrutés toutes les 2 minutes.
- **Prefect** (Prefect Cloud ou serveur Prefect 2/3) : adresse de l'API (`https://api.prefect.cloud/api/accounts/<compte>/workspaces/<espace>` ou `http(s)://hôte:4200/api`) et clé d'API d'un compte de service. Identifiant externe du pipeline : l'identifiant du **déploiement**.
- **Dagster** (Dagster+ ou OSS) : adresse GraphQL (`https://<organisation>.dagster.cloud/<déploiement>/graphql` ou `http(s)://hôte:3000/graphql`), jeton Dagster+ (vide en OSS) et, pour la relance après correctif, l'emplacement du code. Identifiant externe : le **nom du job**.
- **dbt Cloud** : adresse d'accès (`https://cloud.getdbt.com`, `https://emea.dbt.com`…), identifiant du compte et jeton de service (droits *Job Runner*). Identifiant externe : l'**identifiant numérique du job**.
- **dbt Core** (sans API) : webhook générique, en fin de `dbt run` en échec, avec les logs (`logs/dbt.log`) et `"orchestrator": "dbt"`.

Tous les orchestrateurs sont scrutés toutes les 2 minutes ; l'agent relance le pipeline après la fusion d'un correctif, pour vérifier la réparation.

**Lignée OpenLineage** : pour voir, sur la page d'un incident, les jeux de données et les jobs touchés en aval (au-delà du seul projet dbt), configurer le transport HTTP OpenLineage de vos outils (Airflow, dbt-ol, Spark, Dagster…) : `url` = adresse de l'API, `endpoint` = `v1/events/lineage`, et une clé `events:ingest` en `Bearer` (`OPENLINEAGE_URL`, `OPENLINEAGE_ENDPOINT`, `OPENLINEAGE_API_KEY`). Seules les arêtes job → jeu de données sont gardées ; un job est rattaché au pipeline dont l'identifiant externe porte son nom.

**Contrats de données** (même onglet) : pour un pipeline relié à une source PostgreSQL, saisir les tables qu'il lit et cliquer sur **Figer le schéma**. Chaque heure, le worker compare ce schéma au catalogue de la source. Une colonne disparue ou renommée, un type changé ou une colonne ajoutée déclenche la notification « Dérive de schéma détectée avant la panne ». Après un changement voulu de la source, figer à nouveau le schéma.
- **Webhook générique** : clé `events:ingest`, comme en section 5.
- **PostgreSQL en lecture seule** : connecteur, puis affectation comme source du pipeline. Utilisez un rôle sans droit d'écriture ; l'agent impose de toute façon la lecture seule.
- **Fichiers S3** : connecteur S3 (point d'accès https, compartiment, préfixe), puis affectation comme source. Donnez une clé limitée à la lecture de ce préfixe.

### Modèles de langage (BYOK)

Dans **Intégrations › Modèles de langage** : fournisseur, modèle, clé du client, niveau d'envoi des données (métadonnées, masqué ou brut), budgets. Puis routage par tâche : qualification, génération de correctif, explication, embeddings. Sans profil, l'agent reste déterministe (catalogue de règles).

#### Serveur de modèles local : Ollama ou LM Studio

Les deux fournisseurs **Ollama** et **LM Studio** font tourner les modèles sur votre machine ou votre serveur : aucune clé, aucune donnée envoyée à un tiers.

| | Ollama | LM Studio |
| --- | --- | --- |
| Démarrer le serveur | installer Ollama, puis `ollama pull llama3.1` (et `ollama pull nomic-embed-text` pour les embeddings) ; le service écoute seul | charger un modèle, puis onglet *Developer* › *Start Server* |
| Adresse par défaut | `http://localhost:11434` | `http://localhost:1234/v1` |
| Nom du modèle | celui de `ollama list`, par exemple `llama3.1` | celui affiché par LM Studio, par exemple `qwen2.5-7b-instruct` |
| Vérifier que le serveur répond | `curl http://localhost:11434/api/tags` | `curl http://localhost:1234/v1/models` |

Dans **Intégrations › Modèles de langage**, choisir le fournisseur. L'adresse par défaut se remplit seule, la clé peut rester vide. Saisir ensuite le nom du modèle, créer le profil, puis cliquer sur **Vérifier** : le profil n'est activé que si le modèle répond en JSON structuré.

- L'adresse est appelée **depuis le worker**, pas depuis le navigateur. En local, `localhost` désigne votre poste. Si le modèle tourne sur une autre machine, donner son adresse (`http://192.168.1.20:11434`). Pour Ollama, il faut alors le lancer avec `OLLAMA_HOST=0.0.0.0`.
- Choisir un modèle qui suit bien un schéma JSON. Un modèle de 7 à 8 milliards de paramètres convient pour la qualification et l'explication ; la génération de correctifs profite d'un modèle plus grand.
- En **préproduction et en production**, la plateforme refuse `localhost`, les adresses privées et le HTTP simple : le serveur de modèles doit être exposé par une adresse publique en HTTPS, par exemple derrière un reverse proxy authentifié.

### Sécurité des comptes : double authentification et SSO

- **Double authentification (TOTP)** : activée dans `supabase/config.toml` (`[auth.mfa.totp]`), et dans le tableau de bord du projet Supabase en préproduction. Chaque utilisateur l'active depuis **Sécurité du compte** (clic sur son adresse, en haut à droite) : QR code, puis code à 6 chiffres. Elle est ensuite demandée à chaque connexion.
- **SSO SAML** : sur le projet Supabase (offre qui inclut le SSO), `supabase sso add --type saml --metadata-url <URL des métadonnées de l'IdP> --domains entreprise.fr`. Les membres saisissent leur domaine dans « Connexion d'entreprise (SSO) » sur la page de connexion. URL de retour à déclarer : `{APP_URL}/auth/callback`.
- **SSO OIDC** (Microsoft Entra ID, Keycloak, Google Workspace, WorkOS…) : activer le fournisseur dans Supabase Auth, puis lister son nom dans `NEXT_PUBLIC_AUTH_PROVIDERS` (par exemple `azure,keycloak`) : un bouton apparaît sur la page de connexion.
- **Provisionnement SCIM 2.0** : dans **Administration › Équipe et rôles**, carte « Provisionnement SCIM », choisir le rôle des membres provisionnés et cliquer sur **Activer**. Saisir dans l'annuaire (application SCIM d'Entra ID, Okta…) l'URL `{API}/scim/v2` et le jeton affiché une seule fois. L'annuaire crée, désactive et supprime les membres ; un membre provisionné le devient à sa première connexion (SSO conseillé). Un propriétaire n'est jamais retiré par l'annuaire.
- **Exigences du tenant** : dans **Administration › Politique**, « Exiger la double authentification » et « Exiger la connexion SSO ». L'API refuse alors tout jeton qui ne les remplit pas (niveau d'assurance `aal2`, méthode `sso/saml` ou `oauth`). Pour ne pas s'enfermer dehors, on ne peut les activer que connecté ainsi.

### Banc d'injection de pannes sur vos pipelines de test

Dans **Administration › Banc de pannes**, choisir un pipeline relié à un dépôt dbt et à une source PostgreSQL, puis **Lancer le banc**. Le worker lit les modèles du dépôt et un échantillon des tables qu'ils lisent. Il injecte des pannes dans une copie de cet échantillon, jamais dans la source : colonne renommée (avec et sans indice), valeurs nulles, dates au format jour/mois/année, nombres à virgule. Chaque panne suit le vrai parcours de l'agent, et le correctif est exécuté dans la sandbox (E2B en préproduction). Le résultat donne le taux de réparation, les fausses corrections (sortie différente de celle du modèle sain) et le détail par panne.

### Notifications

- **E-mail** : `EMAIL_API_KEY` (Resend) et `EMAIL_FROM` dans `.env`. Sans eux, les liens d'invitation sont seulement affichés.
- **Slack** : URL de webhook entrant dans **Intégrations › Notifications**.
- **Webhooks sortants** : URL https dans **Intégrations › Notifications**, carte Webhooks. Le secret de signature HMAC est affiché une seule fois.

### Sandbox E2B

En développement, la sandbox locale suffit (`SANDBOX_PROVIDER=local`). Pour E2B :

```bash
e2b template build --name autorepair-sandbox --dockerfile sandbox/e2b.Dockerfile
```

Puis `SANDBOX_PROVIDER=e2b`, `E2B_API_KEY` et `E2B_TEMPLATE=autorepair-sandbox`.

### Copie WORM du journal d'audit

`AUDIT_ARCHIVE=local` écrit dans `.audit-archive/` en développement. En préproduction, utilisez `AUDIT_ARCHIVE=s3` avec un compartiment créé avec Object Lock (AWS, Scaleway, OVH, MinIO), et renseignez les variables `AUDIT_ARCHIVE_S3_*`. Les objets y sont gardés 5 ans en mode COMPLIANCE.

## 7. Préproduction

1. **Base** : créer un projet Supabase (avec l'extension pgvector), le lier puis appliquer les migrations :
   ```bash
   pnpm supabase link --project-ref <ref>
   pnpm supabase db push
   ```
   Donner au rôle applicatif un mot de passe fort, hors du dépôt (`alter role autorepair_app login password '…'`). Le seed de développement n'est pas appliqué.
2. **Variables** : `APP_ENV=staging`, `DATABASE_URL` (rôle `autorepair_app`, jamais `postgres`), `SUPABASE_URL` et les clés Supabase, `SECRETS_MASTER_KEY` (32 octets aléatoires en base64, par exemple `python -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"`, gardée dans le gestionnaire de secrets de l'hébergeur), `APP_SIGNING_SECRET`, `APP_URL`, `CORS_ORIGINS`, `SANDBOX_PROVIDER=e2b`.
3. **Inngest** : `INNGEST_DEV=false`, avec `INNGEST_EVENT_KEY` et `INNGEST_SIGNING_KEY` d'Inngest Cloud. Enregistrer l'URL `{worker}/api/inngest` dans Inngest.
4. **Services** : déployer l'API (`uvicorn autorepair_api.main:app`) et le worker (`uvicorn autorepair_worker.main:app`) derrière HTTPS. Déployer l'interface, par exemple sur Vercel, avec les trois variables `NEXT_PUBLIC_*`.
5. **Supabase Auth** : URL du site = `APP_URL`, et URL de redirection `{APP_URL}/auth/callback`.
6. **GitHub** : créer l'App de préproduction avec `scripts/github_app.py --app-url {APP_URL} --webhook-url {API}/v1/webhooks/github`.

### Clé maître des secrets : AWS KMS

En production, la clé maître ne peut venir que d'AWS KMS. Elle le peut aussi en préproduction. La clé de données de chaque tenant est chiffrée par KMS avec un contexte qui la lie à son tenant, et chaque appel figure dans CloudTrail.

1. Dans la console AWS, région Paris (`eu-west-3`) : **KMS › Créer une clé**, de type symétrique, usage « Chiffrer et déchiffrer ». Lui donner un alias, par exemple `alias/autorepair-prod`.
2. Créer un utilisateur IAM réservé à l'application, avec cette seule politique (remplacer l'ARN) :
   ```json
   {
     "Version": "2012-10-17",
     "Statement": [{
       "Effect": "Allow",
       "Action": ["kms:Encrypt", "kms:Decrypt"],
       "Resource": "arn:aws:kms:eu-west-3:<compte>:key/<identifiant>"
     }]
   }
   ```
3. Variables de l'API et du worker : `KMS_PROVIDER=aws`, `AWS_KMS_KEY_ID=alias/autorepair-prod`, `AWS_REGION=eu-west-3`, `AWS_ACCESS_KEY_ID` et `AWS_SECRET_ACCESS_KEY` (plus `AWS_SESSION_TOKEN` pour des identifiants temporaires). `SECRETS_MASTER_KEY` ne sert plus.

Les clés de données déchiffrées restent 5 minutes en mémoire du processus, pour éviter un appel KMS par secret lu.

Une clé chiffrée par un autre fournisseur, ou par une autre clé KMS, est refusée avec un message explicite. Pour passer une base existante de la clé locale à KMS, sans toucher aux secrets eux-mêmes :

```bash
# .env : KMS_PROVIDER=aws, AWS_KMS_KEY_ID…, et SECRETS_MASTER_KEY encore présente (la source)
uv run python scripts/rewrap_keys.py --admin-url postgresql://postgres:…@hôte/postgres          # simulation
uv run python scripts/rewrap_keys.py --admin-url postgresql://postgres:…@hôte/postgres --apply  # écriture
```

Seules les clés de données des tenants sont rechiffrées, en une transaction : tout ou rien. L'outil s'arrête sans rien modifier s'il trouve une clé d'un troisième fournisseur. Arrêter l'API et le worker pendant l'opération, puis retirer `SECRETS_MASTER_KEY` de la configuration.

### Observabilité : Sentry, Langfuse, sonde de disponibilité

Tout est facultatif : sans ces variables, rien ne part. Chaque signal est étiqueté par tenant et, pour l'agent, par incident.

1. **Sentry** (erreurs de l'API et du worker) : créer un projet Python, puis renseigner `SENTRY_DSN` dans l'API et le worker, et `APP_RELEASE` avec la version déployée (le SHA du commit, par exemple). Chaque erreur porte le service (`api` ou `worker`), le tenant et, côté worker, l'incident et l'étape Inngest qui a échoué. Rien de sensible ne part : ni corps de requête, ni cookies, ni en-têtes d'authentification, ni variables locales ; les messages d'erreur passent par le masqueur. `SENTRY_TRACES_SAMPLE_RATE` (0 par défaut) active en plus le suivi des performances. Pour l'interface, créer un second projet Sentry, de type JavaScript, et renseigner `NEXT_PUBLIC_SENTRY_DSN`, `NEXT_PUBLIC_APP_RELEASE` et `NEXT_PUBLIC_APP_ENV` au build (Vercel). Les erreurs non rattrapées et les erreurs de rendu y arrivent, étiquetées par tenant. Les messages sont masqués et les adresses perdent leur requête et leur fragment, qui peuvent porter un jeton.
2. **Langfuse** (appels aux modèles) : créer un projet sur Langfuse Cloud (région UE : `LANGFUSE_HOST=https://cloud.langfuse.com`), puis renseigner `LANGFUSE_PUBLIC_KEY` et `LANGFUSE_SECRET_KEY` dans le worker. Chaque appel devient une *generation* : modèle, jetons, coût, latence, statut (les sorties invalides et les erreurs apparaissent en niveau `ERROR`). Elle est rattachée à la trace de son incident, avec le tenant comme utilisateur. Seules les mesures partent ; `LANGFUSE_CAPTURE_CONTENT=true` y ajoute les prompts et réponses, déjà masqués selon le niveau du profil. Langfuse injoignable ne gêne pas l'agent : chaque appel reste mesuré dans le produit.
3. **Sonde externe** (Better Stack ou UptimeRobot), trois moniteurs vers un seul canal d'alerte :

   | Moniteur | Adresse | Réponse attendue |
   | --- | --- | --- |
   | API et sa base | `GET {API}/health/ready` | 200 (503 si la base est injoignable) |
   | Réception des webhooks | `POST {API}/v1/events/runs`, sans clé | 401 : la route répond et exige une clé |
   | Interface | `GET {APP_URL}/` | 200 |

**Production** : `APP_ENV=production` exige deux choses :
- `KMS_PROVIDER=aws` : la clé maître locale y est refusée ;
- E2B : la sandbox locale y est refusée.

## 8. Contrôles et tests

```powershell
scripts\autorepair.ps1 check   # lint, types et tests, comme la CI ; à faire passer avant chaque commit
scripts\autorepair.ps1 bench   # banc d'injection de pannes (120 pannes), comparé à la référence
$env:TEST_ADMIN_DATABASE_URL = "postgresql://postgres:postgres@127.0.0.1:54322/postgres"; uv run pytest
```

Les tests de base de données créent une base jetable et y appliquent les migrations. Sans PostgreSQL disponible, ils sont ignorés en local.

## 9. Dépannage

| Symptôme | Cause probable | Solution |
| --- | --- | --- |
| `SECRETS_MASTER_KEY manquante` | `.env` incomplet | `uv run python scripts/configure.py` |
| Windows : « l'exécution de scripts est désactivée » | Politique d'exécution de PowerShell | `install.cmd` / `dev.cmd`, ou `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| Windows : erreurs « nom de fichier trop long » pendant `pnpm install` | Chemin du dépôt trop long | cloner dans `C:\dev\autorepair`, `git config --global core.longpaths true` |
| `uv`, `node` ou `pnpm` introuvables dans un nouveau terminal | `~/.local/bin` absent du `PATH` de ce shell (fish, profil personnalisé) | `export PATH="$HOME/.local/bin:$PATH"` dans le profil, ou `fish_add_path ~/.local/bin` |
| Le téléchargement de uv ou de Node.js échoue | Proxy d'entreprise | renseigner `HTTPS_PROXY` ; uv est aussi cherché sur GitHub, sinon l'installer à la main puis relancer |
| Windows : `ports are not available … 54322 … access permissions` au démarrage de Supabase | Windows réserve une plage de ports à son réseau virtuel (WinNAT, Hyper-V, WSL), et 54320-54329 y tombe | `install.cmd` le détecte et, lancé en administrateur, redémarre WinNAT lui-même. Sinon, dans un PowerShell administrateur : `net stop winnat` puis `net start winnat`, et relancer. Plages réservées : `netsh interface ipv4 show excludedportrange protocol=tcp`. Si cela revient à chaque redémarrage, déplacer la plage dynamique au-dessus des ports de Supabase (administrateur, puis redémarrer) : `netsh int ipv4 set dynamic tcp start=55000 num=10536` |
| Windows : port de Supabase « déjà utilisé par un autre programme » | Un PostgreSQL installé localement ou une autre instance écoute sur 5432x | arrêter ce programme, ou `scripts\autorepair.ps1 db-stop` pour une ancienne instance de Supabase |
| Profil Ollama ou LM Studio : la vérification échoue (`APIConnectionError`) | Serveur de modèles arrêté, mauvais port, ou proxy d'entreprise qui intercepte `localhost` | `curl http://localhost:11434/api/tags` (ou `:1234/v1/models`) ; avec un proxy, `NO_PROXY=localhost,127.0.0.1` dans l'environnement du worker |
| Profil Ollama ou LM Studio : connexion réussie mais « sortie structurée » refusée | Modèle trop petit pour suivre un schéma JSON | Choisir un modèle plus capable (8B ou plus), puis revérifier |
| Windows : `docker` introuvable juste après l'installation | Session ouverte avant l'installation | fermer la session, ouvrir Docker Desktop, relancer `install.cmd` |
| Les écrans de l'interface restent en erreur (« Failed to fetch ») | API arrêtée, ou `NEXT_PUBLIC_API_URL` absente de `apps/web/.env.local` | relancer `dev.cmd`, vérifier `apps/web/.env.local` |
| Erreur CORS dans le navigateur | Origine de l'interface absente de `CORS_ORIGINS` | ajouter l'origine exacte (schéma, hôte, port) |
| Le lien de connexion renvoie une erreur de redirection | URL absente des redirections de Supabase Auth | `supabase/config.toml` en local ; réglages Auth du projet en préproduction |
| 401 sur toutes les routes | Jeton Supabase non vérifiable | `SUPABASE_JWT_SECRET` en local, ou `SUPABASE_URL` joignable (JWKS) |
| Rien ne se passe après un échec reçu | Worker ou serveur Inngest arrêté | relancer `dev.cmd` ; voir le tableau de bord Inngest |
| Port déjà utilisé | Ancien processus | `lsof -i :8000` (ou le port en cause), puis arrêter le processus |
| `violates check constraint …` à l'enregistrement (par exemple « llm_profiles_provider_check » en créant un profil Ollama ou LM Studio) | Base locale restée sur une ancienne version : la migration qui autorise la nouvelle valeur n'est pas appliquée | `scripts\autorepair.ps1 db-migrate`, sans rien effacer. `dev.cmd` le fait aussi au démarrage quand Supabase local tourne |
| Repartir d'une base propre | Données locales à jeter | `scripts\autorepair.ps1 db-reset` (efface la base locale) |
