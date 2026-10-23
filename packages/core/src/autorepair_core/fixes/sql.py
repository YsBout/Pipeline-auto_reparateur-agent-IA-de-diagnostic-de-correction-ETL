"""Repérage dans du SQL (et des modèles dbt) pour des éditions textuelles minimales.

`sqlglot` sert à comprendre la requête ; les modifications sont appliquées sur le texte
d'origine, aux positions des jetons, pour que le diff de la Pull Request reste lisible.
Le Jinja de dbt est masqué à longueur égale avant l'analyse : les positions restent justes.
"""

import re
from dataclasses import dataclass
from itertools import pairwise

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.tokenizer_core import Token, TokenType

_JINJA_EXPRESSION = re.compile(r"\{\{.*?\}\}", re.DOTALL)
_JINJA_BLOCK = re.compile(r"\{%.*?%\}|\{#.*?#\}", re.DOTALL)

_CLAUSE_END = {
    TokenType.GROUP_BY,
    TokenType.ORDER_BY,
    TokenType.LIMIT,
    TokenType.HAVING,
    TokenType.QUALIFY,
    TokenType.WINDOW,
    TokenType.SEMICOLON,
}
_SET_OPERATIONS = {TokenType.UNION, TokenType.EXCEPT, TokenType.INTERSECT}


@dataclass(frozen=True)
class Edit:
    start: int
    end: int  # exclusif
    text: str


_JINJA_RELATION = re.compile(r"\{\{\s*(?:ref|source)\s*\(|\{\{\s*this\s*\}\}")


def mask_jinja(sql: str) -> str:
    """`{{ ref('x') }}` devient un identifiant de même longueur ; le reste (config, blocs,
    commentaires) devient des espaces. Les positions du texte d'origine sont conservées."""

    def identifier(match: re.Match[str]) -> str:
        if not _JINJA_RELATION.match(match[0]):
            return blank(match)
        return ("_j" + "_" * len(match[0]))[: len(match[0])]

    def blank(match: re.Match[str]) -> str:
        return re.sub(r"[^\n]", " ", match[0])

    return _JINJA_BLOCK.sub(blank, _JINJA_EXPRESSION.sub(identifier, sql))


def parse(sql: str, dialect: str) -> list[exp.Expr] | None:
    try:
        trees = sqlglot.parse(mask_jinja(sql), read=dialect)
    except SqlglotError:
        return None
    return [tree for tree in trees if tree is not None]


def apply(text: str, edits: list[Edit]) -> str:
    ordered = sorted(edits, key=lambda e: e.start, reverse=True)
    for previous, current in pairwise(ordered):
        if current.end > previous.start:
            raise ValueError("éditions qui se chevauchent")
    for edit in ordered:
        text = text[: edit.start] + edit.text + text[edit.end :]
    return text


def _same_name(identifier: exp.Identifier, name: str) -> bool:
    return identifier.name == name if identifier.quoted else identifier.name.lower() == name.lower()


def _span(node: exp.Expr) -> tuple[int, int] | None:
    meta = node.meta
    if "start" not in meta:
        return None
    return int(meta["start"]), int(meta["end"]) + 1


def column_references(trees: list[exp.Expr], name: str) -> list[exp.Column]:
    return [
        column
        for tree in trees
        for column in tree.find_all(exp.Column)
        if isinstance(column.this, exp.Identifier) and _same_name(column.this, name)
    ]


def column_span(column: exp.Column) -> tuple[int, int] | None:
    """Étendue d'une colonne, qualificatif de table compris (`o.amount`)."""
    end = _span(column.this)
    if end is None:
        return None
    start = end
    for part in ("table", "db", "catalog"):
        if isinstance(qualifier := column.args.get(part), exp.Identifier):
            start = _span(qualifier) or start
    return start[0], end[1]


def is_bare_projection(column: exp.Column) -> bool:
    """Colonne projetée sans alias : son nom est celui de la colonne de sortie."""
    return isinstance(column.parent, exp.Select) and column in column.parent.expressions


def projection_named(trees: list[exp.Expr], name: str) -> list[exp.Expr]:
    """Projections dont la colonne de sortie porte ce nom (colonne nue ou alias)."""
    found = []
    for tree in trees:
        for select in tree.find_all(exp.Select):
            for projection in select.expressions:
                if projection.alias_or_name.lower() == name.lower():
                    found.append(projection)
    return found


def rename_edits(sql: str, trees: list[exp.Expr], old: str, new: str) -> list[Edit]:
    """Renomme les références à une colonne en gardant le nom des colonnes de sortie."""
    edits = []
    for column in column_references(trees, old):
        span = _span(column.this)
        if span is None:
            continue
        replacement = f'"{new}"' if column.this.quoted else new
        if is_bare_projection(column):
            replacement += f" as {sql[span[0] : span[1]]}"
        edits.append(Edit(span[0], span[1], replacement))
    return edits


def wrap_column_edits(sql: str, trees: list[exp.Expr], name: str, template: str) -> list[Edit]:
    """Remplace chaque référence à la colonne par une expression (`template`, avec `{col}`),
    en gardant le nom de la colonne de sortie quand elle est projetée sans alias."""
    edits = []
    for column in column_references(trees, name):
        span = column_span(column)
        if span is None:
            continue
        original = sql[span[0] : span[1]]
        replacement = template.format(col=original)
        if is_bare_projection(column):
            replacement += f" as {sql[_span(column.this)[0] : _span(column.this)[1]]}"  # type: ignore[index]
        edits.append(Edit(span[0], span[1], replacement))
    return edits


def _top_level(tokens: list[Token]) -> list[tuple[int, Token]]:
    depth, result = 0, []
    for token in tokens:
        if token.token_type == TokenType.R_PAREN:
            depth -= 1
        result.append((depth, token))
        if token.token_type == TokenType.L_PAREN:
            depth += 1
    return result


def _outer_select(sql: str, dialect: str) -> list[Token] | None:
    """Jetons de la requête principale (après les CTE), si elle n'a pas d'opération ensembliste."""
    try:
        tokens = sqlglot.tokenize(mask_jinja(sql), read=dialect)
    except SqlglotError:
        return None
    leveled = _top_level(tokens)
    selects = [
        i for i, (depth, t) in enumerate(leveled) if depth == 0 and t.token_type == TokenType.SELECT
    ]
    if not selects:
        return None
    if any(depth == 0 and t.token_type in _SET_OPERATIONS for depth, t in leveled):
        return None
    return [t for _, t in leveled[selects[-1] :]]


def distinct_edit(sql: str, dialect: str) -> Edit | None:
    tokens = _outer_select(sql, dialect)
    if not tokens or len(tokens) < 2 or tokens[1].token_type == TokenType.DISTINCT:
        return None
    select = tokens[0]
    return Edit(select.end + 1, select.end + 1, " distinct")


def filter_edits(sql: str, dialect: str, condition: str) -> list[Edit] | None:
    """Ajoute une condition au WHERE de la requête principale (ou crée le WHERE)."""
    tokens = _outer_select(sql, dialect)
    if tokens is None:
        return None
    leveled = _top_level(tokens)
    top = [t for depth, t in leveled if depth == 0]
    end_index = next((i for i, t in enumerate(top) if t.token_type in _CLAUSE_END), len(top))
    before_end = [
        t
        for depth, t in leveled
        if t.start < (top[end_index].start if end_index < len(top) else len(sql))
    ]
    last = before_end[-1]
    where = next((t for t in top[:end_index] if t.token_type == TokenType.WHERE), None)
    if where is None:
        return [Edit(last.end + 1, last.end + 1, f"\nwhere {condition}")]
    first = top[top.index(where) + 1]
    return [
        Edit(first.start, first.start, "("),
        Edit(last.end + 1, last.end + 1, f")\n  and {condition}"),
    ]
