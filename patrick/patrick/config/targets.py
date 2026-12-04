"""Ce qu'on a le droit de prédire.

- Une série macro (FRED) n'est plus une cible depuis le 2026-10-31 (`config/defaults.py::NON_TARGET_SOURCES`).
- Un actif coté peut être rétrogradé en variable d'entraînement (`D.DEMOTED_TARGETS`, ADR 0035) : il reste dans les groupes du
  catalogue (sa page, son historique) et entre dans l'univers de variables de chaque run (`webapp/forms.universe_excluding`), mais ne
  s'offre plus au lancement.
- Une série inexploitable (`D.DEAD_TARGETS` : plus publiée, ou historique largement figé) n'est plus ni une cible ni une variable.
- Une cible sortie du catalogue (plus servie par Yahoo, retirée de l'univers) garde ses anciens runs en base.

Un seul prédicat par question : `is_withdrawn_target` (une étiquette de run dont on ne suit plus les signaux : macro, rétrogradée, morte),
`non_target_reason` (pourquoi un symbole n'est plus une cible, pour l'afficher), `is_launchable` (offert au lancement).
"""
from __future__ import annotations

from functools import lru_cache

from patrick.config import defaults as D


def macro_symbols() -> frozenset[str]:
    """Les séries macro (FRED) du catalogue : variables d'entraînement seulement, plus des cibles."""
    return frozenset(sym for sym, _, src in D.DEFAULT_TARGET_CHOICES if src in D.NON_TARGET_SOURCES)


@lru_cache(maxsize=1)
def catalogue_symbols() -> frozenset[str]:
    """Tous les symboles du catalogue (groupes par défaut, FRED compris, et univers étendu)."""
    from patrick.config import universe_extension as UX

    return frozenset(sym for items in UX.all_target_groups().values() for sym, _label in items)


def withdrawn_symbols() -> frozenset[str]:
    """Actifs cotés du catalogue qu'on ne lance plus : rétrogradés en variables ou morts."""
    return frozenset(D.DEMOTED_TARGETS) | frozenset(D.DEAD_TARGETS)


def withdrawn_note(symbol: str) -> str:
    """La raison écrite d'une rétrogradation ou d'une mort (texte vide pour tout autre symbole)."""
    return D.DEMOTED_TARGETS.get(symbol) or D.DEAD_TARGETS.get(symbol) or ""


def withdrawn_message(symbol: str) -> str | None:
    """Message de refus d'un nouveau run sur un actif rétrogradé ou mort ; None pour tout autre symbole."""
    if symbol in D.DEAD_TARGETS:
        return D.DEAD_TARGET_MESSAGE.format(symbol=symbol, reason=D.DEAD_TARGETS[symbol])
    if symbol in D.DEMOTED_TARGETS:
        return D.DEMOTED_TARGET_MESSAGE.format(symbol=symbol, reason=D.DEMOTED_TARGETS[symbol])
    return None


def non_target_reason(symbol: str) -> str | None:
    """Pourquoi `symbol` (symbole nu) n'est pas une cible : `macro` (série FRED), `dead` (inexploitable), `demoted` (actif coté gardé
    comme variable), `retired` (hors du catalogue) ; None pour une cible qu'on peut lancer."""
    if symbol in macro_symbols():
        return "macro"
    if symbol in D.DEAD_TARGETS:
        return "dead"
    if symbol in D.DEMOTED_TARGETS:
        return "demoted"
    if symbol not in catalogue_symbols():
        return "retired"
    return None


def is_launchable(symbol: str) -> bool:
    return non_target_reason(symbol) is None


def is_withdrawn_target(label: str) -> bool:
    """`run.target` (symbole, étiquette alpha ou de valeur exacte) désigne-t-il une cible dont on ne suit plus les signaux : une série
    macro (`is_macro_target`), un actif rétrogradé en variable ou une série morte (`withdrawn_symbols`) ? Une cible sortie du catalogue
    n'y est pas : rien ne la prédit plus, ses anciens runs restent de l'historique."""
    from patrick.config.target_label import split_run_label

    symbol = split_run_label(label or "")[0]
    return symbol in macro_symbols() or symbol in withdrawn_symbols()


def is_macro_target(label: str) -> bool:
    """`run.target` (symbole ou étiquette alpha) désigne-t-il une série macro ? Les runs d'avant le 2026-10-31 en portent encore : leurs
    signaux du jour, leur « résultat réel » et leur signal regroupé seraient de la fausse information (aucune de ces séries ne se
    négocie, et leurs scores étaient gonflés par des séries dérivées du même taux), donc rien de ce qu'on suit ne les lit."""
    from patrick.config.target_label import split_run_label

    return split_run_label(label or "")[0] in macro_symbols()


def refuse_non_target(config, *, resumed: bool) -> None:
    """Refuse un NOUVEAU run dont la cible est une série macro, un actif rétrogradé en variable ou une série morte. Un run déjà commencé
    (`patrick resume`) peut être repris : on ne change pas la configuration d'un run enregistré. Point de passage commun du formulaire
    web, de la file (`run_manager.start_run`), du worker et de la ligne de commande : `run_pipeline` l'appelle avant tout téléchargement."""
    if resumed:
        return
    if config.objective.target_source in D.NON_TARGET_SOURCES:
        raise ValueError(D.NON_TARGET_MESSAGE)
    message = withdrawn_message(config.objective.target_symbol)
    if message:
        raise ValueError(message)


def min_history_years_for(symbol: str, requested: int = D.DEFAULT_MIN_HISTORY_YEARS) -> int:
    """Historique minimal exigé pour `symbol` : le seuil demandé, sauf s'il vaut le défaut global et que la classe de la cible a le sien
    (`D.MIN_HISTORY_YEARS_BY_CLASS` : 5 ans pour une crypto). Un seuil choisi à la main (différent du défaut) est toujours gardé."""
    if requested != D.DEFAULT_MIN_HISTORY_YEARS:
        return requested
    from patrick.config.asset_classes import class_of_symbol

    return D.MIN_HISTORY_YEARS_BY_CLASS.get(class_of_symbol(symbol) or "", requested)
