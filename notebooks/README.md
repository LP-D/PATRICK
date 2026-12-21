# Notebooks

Recherche d'origine sur le VIX (Colab / local). Le pipeline actuel vit dans le package `patrick/` ; ces notebooks sont
conservés comme historique de la démarche et ne sont pas exécutés par l'application.

| Dossier | Contenu |
|---|---|
| `VIX_ML3.ipynb` | notebook de machine learning principal d'origine (version corrigée) |
| `archive/` | versions antérieures et variantes d'exploration (amplitude, stacking, deep learning, EGARCH, régimes…), dont `VIX_ML3_original_uncorrected.ipynb` (avant correctifs) et `RAPPORT_VIX.pdf` ; les copies identiques ont été fusionnées |
| `final_campaign/` | campagne finale : variables, scan ML, Optuna, TFT |
| `production/` | notebook de production et simulation de portefeuille |
| `research/` | benchmarks VAR / VECM |
| `validation/` | validations : seuil calibré, champion walk-forward, sélection de variables, volatilité OHLC, CV purgée, routage de régime, détection de pics, stacking, TFT |
| `VIX_RESEARCH_CONSOLIDATED.ipynb` | exploration complète du VIX sans champion présélectionné : découverte automatique des classifieurs, sélection walk-forward par horizon et calcul des Sharpe/Sortino d'une stratégie VXX explicite. Les estimateurs à mise à l'échelle cubique sont consignés comme exclus; CatBoost est plafonné à 100 arbres, comme les autres boosters, pour garder le scan réalisable sur des plis expansifs. |

Le notebook sauvegarde les plis dans `outputs_reference_amplitude/` et peut reprendre un scan interrompu lorsque les métadonnées des checkpoints correspondent aux données et paramètres courants. La variable d'environnement facultative `VIX_DATA_END_DATE` fixe la date de fin exclusive des téléchargements; sans elle, le notebook prend la date du jour plus un jour.
