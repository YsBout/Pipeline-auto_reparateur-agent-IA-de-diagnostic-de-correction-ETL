"""Correcteurs par catégorie (docs/SYSTEME_MULTI_AGENT.md, étape 3).

Chaque catégorie de panne du diagnostic a son correcteur spécialisé : les consignes générales du
correcteur, plus une méthode propre à la catégorie (ce qu'il faut vérifier, la forme de
correctif attendue, les pièges). Même tâche LLM que le correcteur général (`fix_generation`),
donc même modèle, même budget et mêmes contrôles (contrôle statique, sandbox, relecteur).

Désactivé par défaut. Pour une catégorie sans spécialiste (« inconnue »), le correcteur général
répond comme avant.
"""

from dataclasses import dataclass

from autorepair_core.administration import Policy
from autorepair_core.agent.specialists import enabled


@dataclass(frozen=True)
class CategoryFixer:
    category: str
    label: str
    method: str


CATEGORY_FIXERS: dict[str, CategoryFixer] = {
    fixer.category: fixer
    for fixer in (
        CategoryFixer(
            "schema",
            "schéma et colonnes",
            "Panne de schéma (colonne absente, renommée ou de type changé dans la source). "
            "Méthode : repère dans les preuves et l'échantillon le nouveau nom ou type ; "
            "adapte seulement la lecture de la source (`old as new`, `cast`) pour que les colonnes "
            "de sortie gardent leur nom et leur type. Ne renomme jamais une colonne de sortie et "
            "ne supprime aucune colonne en aval.",
        ),
        CategoryFixer(
            "format",
            "formats et types",
            "Panne de format (date, nombre, séparateur décimal ou de milliers, booléen). "
            "Méthode : identifie dans l'échantillon le format réellement reçu ; normalise-le au "
            "plus près de la source (`replace`, `to_date`, `to_timestamp`, `nullif`) avant le "
            "`cast`, en gardant le type de sortie. Ne jette aucune ligne pour un problème de "
            "format ; une valeur impossible à convertir devient NULL.",
        ),
        CategoryFixer(
            "values",
            "valeurs aberrantes et manquantes",
            "Panne de valeurs (NULL inattendu, valeur hors limites, débordement numérique). "
            "Méthode : ne modifie pas les valeurs valides ; écarte ou neutralise seulement les "
            "lignes fautives, avec une condition explicite fondée sur les bornes observées dans "
            "l'échantillon ou le type cible. Préfère une mise en quarantaine (un modèle à part qui "
            "garde les lignes écartées) à une suppression silencieuse quand le dépôt en a déjà.",
        ),
        CategoryFixer(
            "duplicates",
            "doublons et clés",
            "Panne de doublons (clé non unique, test `unique` en échec). "
            "Méthode : déduplique sur la clé citée par l'erreur, avec un ordre déterministe pour "
            "choisir la ligne gardée (`row_number() over (partition by … order by …)`, la plus "
            "récente d'abord si une date existe). N'utilise pas `distinct` sur toutes les "
            "colonnes et ne change pas la clé.",
        ),
        CategoryFixer(
            "encoding",
            "encodage",
            "Panne d'encodage (caractère invalide, UTF-8 attendu). "
            "Méthode : corrige la lecture à l'endroit cité par la trace (paramètre `encoding`, "
            "`errors=`) ou nettoie la colonne fautive en SQL ; ne change pas les autres lectures.",
        ),
        CategoryFixer(
            "constraint",
            "contraintes",
            "Panne de contrainte (clé étrangère, non-nullité, contrainte d'unicité ou de valeur). "
            "Méthode : ne relâche jamais la contrainte elle-même ; écarte ou corrige en amont les "
            "lignes qui la violent, avec une condition explicite, et laisse les autres intactes.",
        ),
    )
}


def category_fixer(policy: Policy, category: str) -> CategoryFixer | None:
    """Spécialiste de la catégorie si les correcteurs par catégorie sont activés, sinon None."""
    if not enabled(policy, "category_fixers"):
        return None
    return CATEGORY_FIXERS.get(category)
