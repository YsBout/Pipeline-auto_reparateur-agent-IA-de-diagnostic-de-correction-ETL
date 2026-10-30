# Simuler une panne en local

Ce guide fait vivre le pipeline auto-réparateur sur votre poste, sans compte externe. Une vraie panne dbt est réparée par l'agent, qui lit les données d'une base PostgreSQL locale.

Le scénario est le suivant.

- La base « client » contient la table `demo_shop.stg_orders`, dont la colonne de montant s'appelle `amount`.
- Le dépôt dbt du client contient le modèle `fct_orders`, qui lit encore `amount_eur`, l'ancien nom de cette colonne.
- Le run échoue avec `column "amount_eur" does not exist`.
- L'agent qualifie la panne (dérive de schéma, colonne renommée) et lit un échantillon de `stg_orders` dans la base locale.
- Il propose le correctif `amount as amount_eur`, puis le teste en sandbox sur cet échantillon.

Prérequis : l'installation est faite (`scripts/install.sh` ou `install.cmd`, voir [INSTALLATION.md](INSTALLATION.md)) et Supabase local est démarré.

## 1. Démarrer les services et se connecter

```powershell
dev.cmd                       # Linux, macOS : uv run python scripts/dev.py
```

1. Ouvrir http://localhost:3000 et demander un lien de connexion avec votre adresse. Elle peut être inventée, par exemple `vous@exemple.fr`.
2. Ouvrir la boîte mail de test sur http://127.0.0.1:54324 et cliquer sur le lien reçu.
3. Créer votre tenant (nom et identifiant).

## 2. Lancer la démonstration : un clic

Sur le **Tableau de bord**, cliquer sur **« Lancer une démo »**. Ce bouton n'existe qu'en développement, pour un administrateur des intégrations. Pour un tenant neuf, le panneau est déjà ouvert ; sinon, le bouton se trouve en haut à droite.

En un clic :

1. une base « client » est créée dans votre PostgreSQL local : le schéma `demo_shop`, la table `stg_orders` (3 commandes) et le rôle `autorepair_demo_reader`, qui n'a que le droit de lecture ;
2. elle est **reliée à votre tenant comme source**, sous le nom « Base locale de démonstration » (visible dans Intégrations › Orchestrateurs et sources) ;
3. le pipeline dbt « Commandes (démo) » est créé. Son dépôt local est `.simulation/workspaces/shop`, un dossier ignoré par Git ;
4. le run du pipeline **échoue**, comme chez un client ;
5. la page de l'incident s'ouvre et se met à jour seule pendant que l'agent travaille.

`dev.cmd` renseigne lui-même, au démarrage, les deux réglages nécessaires dans `.env` : `DEV_WORKSPACES_DIR` et `DEMO_ADMIN_DATABASE_URL`. Si le bouton répond « démonstration non configurée », il suffit de redémarrer les services (`dev.cmd`).

Relancer la démonstration ne crée pas de doublon. Tant que l'incident est ouvert, le nouvel échec s'y ajoute comme une occurrence. Le mot de passe du rôle de lecture est renouvelé à chaque fois et rangé chiffré au coffre du tenant.

### Variante en ligne de commande

Le même scénario existe en ligne de commande. L'échec y passe par le **webhook public** (compte de service et clé d'ingestion), exactement comme chez un client :

```powershell
scripts\autorepair.ps1 simulate -Email vous@exemple.fr
# Linux, macOS : uv run python scripts/simulate.py --email vous@exemple.fr
```

Si vous avez plusieurs tenants, ajoutez `--tenant <identifiant>` (Windows : `-Tenant <identifiant>`).

## 3. Suivre la réparation

| Où | Ce qu'on y voit |
| --- | --- |
| http://127.0.0.1:8288 (Inngest) | Les étapes de l'agent, l'une après l'autre : qualifier, chercher en mémoire, corriger, tester, soumettre |
| La page de l'incident (ouverte par le bouton) | Le suivi **« Réparation par l'agent »** : échec reçu, diagnostic, correctif proposé, testé en sandbox, validation humaine, mis à jour en direct. Puis le diagnostic (dérive de schéma, colonne renommée, confiance), le correctif, son diff et son état **testé** |
| http://localhost:3000 (Tableau de bord) | L'incident dans l'activité du jour, la répartition par état, les incidents récents |
| Intégrations › Orchestrateurs et sources | La source « Base locale de démonstration », **opérationnelle** après la lecture de l'échantillon |

Le correctif de la simulation vient du catalogue de règles : aucun modèle de langage n'est nécessaire. Pour voir aussi l'explication rédigée par un modèle, sans clé ni service externe, branchez Ollama ou LM Studio (section « Serveur de modèles local » d'[INSTALLATION.md](INSTALLATION.md)) et affectez le profil à la tâche « explication ».

Sans dépôt GitHub, le correctif **testé** arrive quand même dans la **File de validation**, sans Pull Request : on y lit la cause, le diff, la preuve de test et le risque, puis on approuve ou on rejette. L'agent ne modifie jamais les fichiers locaux : approuver enregistre la décision, le diff reste à appliquer à la main. Pour une vraie Pull Request, voir la section 6 ci-dessous.

## 4. Se connecter soi-même à la base locale

Pour regarder ou modifier les données que lit l'agent :

| Usage | Adresse |
| --- | --- |
| Administration (tout voir) | `postgresql://postgres:postgres@127.0.0.1:54322/postgres` |
| Interface graphique | Supabase Studio, http://127.0.0.1:54323, *Table Editor*, schéma `demo_shop` |

```bash
psql postgresql://postgres:postgres@127.0.0.1:54322/postgres
```
```sql
select * from demo_shop.stg_orders;
-- Ajouter des commandes : la prochaine simulation les lira dans son échantillon.
insert into demo_shop.stg_orders values (4, 15.00, '2026-10-03');
```

Les tables du produit (incidents, correctifs, journal d'audit) sont dans le schéma `app`. Avec le rôle `postgres`, on y voit tous les tenants, car ce rôle n'est pas soumis à la RLS.

## 5. Brancher votre propre base à la place

La même démarche vaut pour une base à vous, locale ou distante.

1. Créer un rôle en lecture seule :
   ```sql
   create role autorepair_lecteur login password 'un-mot-de-passe-fort';
   grant usage on schema public to autorepair_lecteur;
   grant select on all tables in schema public to autorepair_lecteur;
   ```
2. Dans **Intégrations › Orchestrateurs et sources**, créer un connecteur **PostgreSQL** : hôte, port, base, utilisateur, `sslmode` (`disable` en local, `require` ailleurs), schéma par défaut et mot de passe.
3. Dans le tableau « Affectation aux pipelines », choisir ce connecteur comme **source** du pipeline.
4. Envoyer un échec de ce pipeline, par l'orchestrateur ou par l'API, comme en section 5 d'[INSTALLATION.md](INSTALLATION.md). La clé d'ingestion créée par la simulation en ligne de commande convient aussi.

L'agent lit au plus 1 000 lignes par table citée par le modèle (`ref()` et `source()`), dans une transaction en lecture seule limitée à 15 secondes.

## 6. Aller jusqu'à la Pull Request : essai avec GitHub

Avec une App GitHub, le correctif testé devient une vraie Pull Request sur un dépôt à vous, qui arrive dans la **File de validation**. Approuver depuis l'interface fusionne la Pull Request. Comptez 15 minutes.

### 6.1 Mettre le dépôt de démonstration sur GitHub

1. Lancer une première fois la démonstration (section 2) : elle crée le dossier `.simulation/workspaces/shop`.
2. Sur GitHub, créer un dépôt **privé et vide**, par exemple `autorepair-demo-shop` (sans README).
3. Le remplir avec ce dossier (Linux, macOS ou PowerShell) :
   ```bash
   cd .simulation/workspaces/shop
   git init -b main
   git add .
   git commit -m "Dépôt de démonstration"
   git remote add origin https://github.com/<votre-compte>/autorepair-demo-shop.git
   git push -u origin main
   ```

### 6.2 Créer l'App GitHub

**En un clic (recommandé)** : `scripts\autorepair.ps1 github-app` (Linux, macOS : `uv run python scripts/github_app.py`). Le navigateur s'ouvre sur GitHub, réglages préremplis ; cliquez sur **Create GitHub App**. Le script remplit `.env` lui-même : passez directement à la fin de la section 6.3 (redémarrer les services).

**À la main**, si vous préférez :


Sur GitHub : **Settings › Developer settings › GitHub Apps › New GitHub App**.

| Champ | Valeur |
| --- | --- |
| GitHub App name | un nom libre et unique, par exemple `autorepair-<votre-compte>` |
| Homepage URL | `http://localhost:3000` |
| Callback URL | `http://localhost:3000/git/github/callback` |
| Request user authorization (OAuth) during installation | **coché** |
| Webhook › Active | **décoché** pour un essai local (voir 6.5) |
| Repository permissions › Contents | **Read and write** |
| Repository permissions › Pull requests | **Read and write** |
| Where can this GitHub App be installed? | Only on this account |

Puis **Create GitHub App**, et sur la page de l'App :

1. noter l'**App ID** et le **Client ID** ; le nom court (*slug*) est la fin de l'adresse publique de l'App, `https://github.com/apps/<slug>` ;
2. **Generate a new client secret**, et le copier tout de suite : il n'est affiché qu'une fois ;
3. **Generate a private key** : un fichier `.pem` est téléchargé.

### 6.3 Renseigner `.env`

Ouvrir le fichier `.pem` dans un éditeur de texte et copier tout son contenu, lignes `BEGIN` et `END` comprises, **entre guillemets** :

```bash
GITHUB_APP_ID=123456
GITHUB_APP_SLUG=autorepair-votre-compte
GITHUB_CLIENT_ID=Iv23li...
GITHUB_CLIENT_SECRET=...
GITHUB_APP_PRIVATE_KEY="-----BEGIN RSA PRIVATE KEY-----
MIIEow...
...
-----END RSA PRIVATE KEY-----"
```

Ces valeurs restent dans `.env`, qui n'est jamais versionné : ne les collez ni dans un ticket, ni dans une conversation. Redémarrer ensuite les services (`dev.cmd`).

### 6.4 Connecter et relier le pipeline

1. **Intégrations › Dépôts Git** : **Connecter GitHub**, puis installer l'App en choisissant **Only select repositories** et le seul dépôt `autorepair-demo-shop`. GitHub vous renvoie vers l'interface, qui affiche la connexion.
2. **Intégrations › Orchestrateurs et sources**, tableau « Affectation aux pipelines » : pour **Commandes (démo)**, choisir l'hébergeur **GitHub** et saisir le dépôt `<votre-compte>/autorepair-demo-shop`.
3. **Tableau de bord › Lancer une démo**. La démonstration garde désormais ce dépôt : l'agent lit le modèle sur GitHub, teste le correctif en sandbox, puis ouvre la Pull Request.
4. **File de validation** : le correctif y apparaît avec son diff, sa preuve et sa confiance. **Approuver** fusionne la Pull Request sur GitHub ; **Rejeter** la ferme.

En développement, les deux coexistent : un dépôt `organisation/dépôt` est lu sur GitHub, un nom simple (`shop`) désigne un dossier local de `.simulation/workspaces`. Pour revenir à la démonstration locale, il suffit de remettre `shop` comme dépôt du pipeline.

### 6.5 Recevoir les décisions prises sur GitHub (facultatif)

Les décisions prises dans l'interface n'ont pas besoin de webhook. Pour que la fusion ou la fermeture faite **directement sur GitHub** remonte aussi, GitHub doit pouvoir joindre votre API locale, par un tunnel :

```bash
cloudflared tunnel --url http://127.0.0.1:8000     # ou : ngrok http 8000
```

Dans l'App, cocher **Webhook › Active**, avec l'URL `https://<adresse-du-tunnel>/v1/webhooks/github` et un secret, puis s'abonner à l'événement **Pull request**. Les événements d'installation sont envoyés d'office. Mettre le même secret dans `GITHUB_WEBHOOK_SECRET` et redémarrer.

## 7. Dépannage

| Symptôme | Cause probable | Solution |
| --- | --- | --- |
| `Aucun tenant pour …` | Pas encore connecté, ou adresse différente | Se connecter à l'interface et créer le tenant, puis relancer avec la même adresse |
| `API injoignable` | Services arrêtés | `dev.cmd` |
| « démonstration non configurée » | `.env` installé avant la démonstration | Redémarrer les services : `dev.cmd` complète `.env` |
| « PostgreSQL local injoignable » | Supabase arrêté | `scripts\autorepair.ps1 db-start` |
| Pas de bouton « Lancer une démo » | Hors développement, ou sans la permission de gérer les intégrations | Vérifier `APP_ENV=development` ; se connecter avec un compte administrateur ou propriétaire |
| Encadré rouge « Panne de l'agent à l'étape … » sur l'incident ou dans la file de validation | Une étape de la réparation a échoué ; le message en donne la cause | Corriger la cause indiquée ; l'agent réessaie seul et l'encadré disparaît |
| L'incident reste « ouvert », rien dans Inngest | Serveur Inngest ou worker arrêté | Vérifier http://127.0.0.1:8288 ; relancer `dev.cmd` |
| Diagnostic présent, mais pas de correctif | Dépôt du pipeline introuvable : ni dossier local, ni `organisation/dépôt` GitHub | Remettre `shop` (dossier local) ou le dépôt GitHub dans Intégrations › Orchestrateurs et sources |
| « Connecter GitHub » ne ramène pas à l'interface | Callback URL de l'App différente de `http://localhost:3000/git/github/callback`, ou case OAuth décochée | Corriger les réglages de l'App (section 6.2) |
| `401` ou « clé privée invalide » dans les logs du worker | Clé collée sans guillemets ou tronquée | Recopier tout le `.pem` entre guillemets (section 6.3) |
| Correctif dans la file de validation, mais pas de Pull Request | Dépôt local, App installée sur un autre dépôt, permissions en lecture seule, ou correctif retenu par la politique du tenant | Pour la démonstration locale, c'est normal. Sinon : réinstaller l'App sur le bon dépôt (Contents et Pull requests en écriture), ou revoir le seuil de confiance dans Administration › Politique |
| Pas de correctif, pipeline en « observation » | Niveau d'autonomie 0 | Le script remet le niveau 1 ; sinon Administration › Agent et pipelines |
| Source « en erreur » | Base arrêtée ou mot de passe changé à la main | `scripts\autorepair.ps1 db-start`, puis relancer la simulation (le connecteur est recréé) |

Pour tout effacer : bouton « Nettoyer la démo » de la page d'accueil (ou `DELETE /v1/tenants/{id}/demo`, en développement seulement). Il supprime le pipeline de simulation avec ses incidents, correctifs et mémoire, le connecteur, le dossier du dépôt local, la base source `demo_shop` et son rôle de lecture, et désactive le compte de service de la simulation ; les autres pipelines du tenant ne sont pas touchés et l'action est journalisée. Une nouvelle simulation repart de zéro. Autre possibilité, `scripts\autorepair.ps1 db-reset`, qui efface toute la base locale.
