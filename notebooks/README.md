# Notebooks

Recherche sur le VIX, menée avant l'application. Le pipeline actuel vit dans le package `patrick/` ; l'application n'exécute pas ce dossier.

| Fichier | Contenu |
|---|---|
| `VIX_RESEARCH_CONSOLIDATED.ipynb` | notebook maître : toute la recherche, recalculée avec un protocole unique et corrigé |
| `reference/RAPPORT_VIX.pdf` | rapport d'origine (chiffres historiques) |
| `reference/vix_models_metadata.parquet` | scores des 7 435 modèles entraînés pendant la recherche |
| `reference/alfred_premieres_publications.csv` | NFCI et STLFSI4 tels que publiés à l'origine (source : ALFRED, relevé du 22/12/2026) |

## Lancer le notebook maître

1. L'ouvrir dans VS Code et choisir le noyau de `patrick/.venv`.
2. Cliquer sur **Tout exécuter**. Aucune clé ni saisie n'est nécessaire, seulement une connexion Internet au premier lancement. Le profil `rapide` a pris 43 minutes ; compter davantage si le PC est occupé.

Le profil `rapide` est celui des résultats enregistrés. Le profil `complet` (variable `PROFIL` dans la première cellule de code, ou variable
d'environnement `VIX_PROFIL`) élargit l'univers et les grilles ; il demanderait plusieurs heures et n'a jamais été exécuté en entier.

Les données téléchargées vont dans `.cache_vix/` et le tableau de synthèse dans `sorties_vix/`. Git ignore ces deux dossiers.

## Anciens notebooks

Les 45 notebooks d'origine ont été retirés une fois leur logique reprise dans le notebook maître. Sa dernière partie indique où se trouve chacun. Elle liste aussi
les quelques idées qui n'ont pas été recalculées, et pourquoi.
Ils restent dans l'historique git. Pour en récupérer un :

```
git checkout 0b84c3fc -- notebooks/validation/VIX_STACKING_WF.ipynb
```
