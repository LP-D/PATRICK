# PATRICK

PATRICK entraîne des modèles de machine learning sur des séries financières pour **prédire la direction d'un actif** (quatre classes : baisse
forte, baisse faible, hausse faible, hausse forte, à un horizon donné), puis dit **si ce signal survit** à la validation statistique. Un « non »
clairement établi est un résultat réussi.

- **Recherche** : un pipeline par actif, de l'ingestion (Yahoo Finance, FRED à la date de publication) à l'export du modèle, en passant par les
  variables, leur sélection (SHAP), la grille de modèles, le réglage (Optuna) et la validation (walk-forward ou CPCV, holdout terminal).
- **Validité intégrée** : embargo, compteur d'essais cumulé, Sharpe déflaté, probabilité de surapprentissage, test de Diebold-Mariano contre des
  références simples, correction des fausses découvertes entre cibles. Rien de cela n'est optionnel après coup.
- **Application locale** (FastAPI, Jinja2) : lancer des entraînements, suivre les prédictions du jour, simuler des fonds, étudier des séries,
  analyser un patrimoine. Les pages sont décrites dans [docs/PRODUCT.md](docs/PRODUCT.md).
- **Bureau Windows** : une icône, mise à jour automatique, résultats échangés entre deux PC par un dossier partagé.

PATRICK n'est pas un conseil en investissement : aucune page ne recommande d'acheter ou de vendre.

## Installer (Windows)

Télécharger le dépôt et double-cliquer sur `app\Installer.bat`, ou dans PowerShell :

    powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://raw.githubusercontent.com/LP-D/PATRICK/main/app/Installer.ps1 | iex"

Git et Python (3.11 ou plus) sont installés au besoin. L'application suit la branche `stable`, qui n'avance que lorsque toute la CI est verte.
Mode d'emploi : [app/LISEZMOI.txt](app/LISEZMOI.txt). Fonctionnement : [docs/ops/application-bureau.md](docs/ops/application-bureau.md).

## En ligne de commande

    cd patrick
    pip install -e ".[web,dev]"
    patrick serve            # http://127.0.0.1:8000
    pytest                   # suite rapide

Toutes les commandes : [docs/COMMANDES.md](docs/COMMANDES.md). Essayer l'interface sur des données synthétiques : `patrick demo`.

## Documentation

Tout est dans `docs/`, à partir de l'[index](docs/index.md).

| Pour | Document |
|---|---|
| Savoir ce que fait chaque page | [PRODUCT.md](docs/PRODUCT.md) |
| Comprendre le code | [ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Comprendre la méthode et ses preuves | [METHODOLOGY.md](docs/METHODOLOGY.md) |
| Connaître les limites | [KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md) |
| Savoir pourquoi une décision a été prise | [adr/](docs/adr/README.md) |
| Contribuer | [CONTRIBUTING.md](docs/CONTRIBUTING.md) |

## Licence

Tous droits réservés (copyright Léon, 2026) : voir [LICENSE](LICENSE). Le dépôt est public pour être consulté, pas pour être réutilisé. Les
polices de l'interface gardent leurs propres licences.
