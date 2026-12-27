"""Commandes `patrick fund spread-record` et `spread-report` (QT10, `fund/spread_log.py`)."""
from __future__ import annotations

import typer

VERDICTS = {"none": "aucun écart relevé", "short": "trop peu de jours pour conclure", "holds": "la médiane du modèle tient", "under": "le modèle sous-estime l'écart",
            "over": "le modèle surestime l'écart"}


def register(fund_app: typer.Typer) -> None:
    fund_app.command(name="spread-record")(spread_record)
    fund_app.command(name="spread-report")(spread_report)


def spread_record() -> None:
    """Relève maintenant l'écart achat-vente des titres en séance et l'ajoute à l'historique (à lancer entre 15 h 30 et 17 h 30)."""
    from patrick.fund import spread_log

    done = spread_log.record()
    typer.echo(f"{len(done['recorded'])} écart(s) relevé(s), {len(done['closed'])} titre(s) hors séance, "
               f"{len(done['missing'])} sans cotation exploitable{' : ' + ', '.join(done['missing']) if done['missing'] else ''}, "
               f"{len(done['untraded'])} indice(s) sans carnet d'ordres")
    typer.echo(f"Historique : {spread_log.history_path()}")


def spread_report() -> None:
    """Bilan des écarts relevés, par classe de frais, contre la médiane du modèle (aucun frais n'est changé)."""
    from patrick.fund import spread_log

    for row in spread_log.report():
        seen = "—" if row["measured_bps"] is None else f"{row['measured_bps']:.2f} pb ({row['low']:.2f} à {row['high']:.2f})"
        ratio = "" if row["ratio"] is None else f" x{row['ratio']:.1f}"
        typer.echo(f"  {row['fee_class']:<14} modèle {row['model_bps']:>5} pb · observé {seen}{ratio} · {row['days']} jour(s) · "
                   f"{VERDICTS[row['verdict']]}")
