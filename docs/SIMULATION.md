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

```bash
make dev                      # Windows : dev.cmd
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

`make dev` et `dev.cmd` renseignent eux-mêmes, au démarrage, les deux réglages nécessaires dans `.env` : `DEV_WORKSPACES_DIR` et `DEMO_ADMIN_DATABASE_URL`. Si le bouton répond « démonstration non configurée », il suffit de redémarrer les services.

Relancer la démonstration ne crée pas de doublon. Tant que l'incident est ouvert, le nouvel échec s'y ajoute comme une occurrence. Le mot de passe du rôle de lecture est renouvelé à chaque fois et rangé chiffré au coffre du tenant.

### Variante en ligne de commande

Le même scénario existe en ligne de commande. L'échec y passe par le **webhook public** (compte de service et clé d'ingestion), exactement comme chez un client :

```bash
make simulate EMAIL=vous@exemple.fr
# sans make :  uv run python scripts/simulate.py --email vous@exemple.fr
# Windows :    scripts\autorepair.ps1 simulate -Email vous@exemple.fr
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

Sans hébergeur Git (GitHub ou GitLab), le parcours s'arrête au correctif **testé**. L'agent ne modifie jamais les fichiers locaux, et la soumission en Pull Request, qui alimente la **File de validation**, demande un dépôt hébergé (section 6 d'[INSTALLATION.md](INSTALLATION.md)).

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
4. Envoyer un échec de ce pipeline, par l'orchestrateur ou par l'API, comme en section 5 d'[INSTALLATION.md](INSTALLATION.md). La clé d'ingestion créée par `make simulate` convient aussi.

L'agent lit au plus 1 000 lignes par table citée par le modèle (`ref()` et `source()`), dans une transaction en lecture seule limitée à 15 secondes.

## 6. Dépannage

| Symptôme | Cause probable | Solution |
| --- | --- | --- |
| `Aucun tenant pour …` | Pas encore connecté, ou adresse différente | Se connecter à l'interface et créer le tenant, puis relancer avec la même adresse |
| `API injoignable` | Services arrêtés | `make dev` (Windows : `dev.cmd`) |
| « démonstration non configurée » | `.env` installé avant la démonstration | Redémarrer les services : `make dev` / `dev.cmd` complètent `.env` |
| « PostgreSQL local injoignable » | Supabase arrêté | `make db-start` (Windows : `scripts\autorepair.ps1 db-start`) |
| Pas de bouton « Lancer une démo » | Hors développement, ou sans la permission de gérer les intégrations | Vérifier `APP_ENV=development` ; se connecter avec un compte administrateur ou propriétaire |
| L'incident reste « ouvert », rien dans Inngest | Serveur Inngest ou worker arrêté | Vérifier http://127.0.0.1:8288 ; relancer `make dev` |
| Diagnostic présent, mais pas de correctif | `GITHUB_APP_ID` renseigné : le worker lit alors les dépôts sur GitHub, pas le dossier local | Vider `GITHUB_APP_ID` dans `.env` pour la démonstration, puis redémarrer |
| Pas de correctif, pipeline en « observation » | Niveau d'autonomie 0 | Le script remet le niveau 1 ; sinon Administration › Agent et pipelines |
| Source « en erreur » | Base arrêtée ou mot de passe changé à la main | `make db-start`, puis relancer la simulation (le connecteur est recréé) |

Pour tout effacer : supprimer le dossier `.simulation/`, le connecteur et le pipeline de simulation dans l'interface, et `drop schema demo_shop cascade; drop role autorepair_demo_reader;` en `postgres`. Autre possibilité, `make db-reset`, qui efface toute la base locale.
