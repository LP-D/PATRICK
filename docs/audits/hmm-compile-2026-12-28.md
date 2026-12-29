# HMM : boucle compilée avec numba (28/12/2026)

La récursion causale du HMM appelait `logsumexp` et `norm.logpdf` jour par jour, état par état, à deux endroits
(`vol_models.hmm_filtered_states`, `regime_detection._causal_forward_filtered_probs`). `features/hmm_fast.py` la compile.
Mesures faites sur le PC de Léon.

## Choix du langage

HMM entier (estimation et filtre) porté dans trois langages avec le même algorithme, sur le code du 26/12 (e3a89507). Entraînement de
référence en walk-forward, deux essais par version, l'un après l'autre.

| Version | HMM entier | Entraînement complet |
|---|---|---|
| D'origine | 399 ms | 353 s et 334 s |
| C++ | 10,1 ms | 299 s et 296 s |
| Rust | 9,9 ms | 349 s (essai lent, inexpliqué) et 299 s |
| numba | 10,4 ms | 306 s et 305 s |
| numba, boucle du filtre seule | environ 21 ms | 302 s en moyenne |

- Les langages ne se départagent pas : leurs écarts sont plus petits que la variation entre deux essais de l'original (19 s).
- Porter aussi l'estimation ne gagne rien de mesurable et change 2 configurations sur 160 (AUC directionnelle : 0,006 au plus).
- numba est déjà installé par shap. C++ ou Rust demanderait de compiler et de livrer une DLL sur les deux PC.

**Décision.** Compiler la boucle du filtre, garder l'estimation de hmmlearn.

## Écart avec l'original

- Probabilités : 2,3e-11 au plus sur 36 essais (12 séries, 2, 3 et 4 états). numpy et numba n'arrondissent pas l'exponentielle et le
  logarithme de la même façon.
- L'original n'est pas reproductible au bit près : sur plusieurs fils, son k-means de départ change au dernier chiffre d'un appel à l'autre
  (jusqu'à 7e-13 sur les probabilités). À un seul fil, il l'est.
- Entraînement de référence complet sur `main` du 28/12 (6a85d122), avant et après, lancés côte à côte : même empreinte de résultats
  (`afcc230cf027`), même modèle choisi. Durées, PC chargé : 631 s avant, 581 s après (−8 %, un seul essai).

## Limites

- Le premier appel de chaque processus charge numba : environ 0,5 s, un peu plus à la toute première compilation.
- Un plantage isolé (erreur mémoire) a été vu le 27/12 avec un prototype qui compilait aussi d'autres boucles. Cause inconnue, jamais
  reproduit : 24 processus lancés par trois, cache de numba vide à chaque fois, 1 500 appels chacun, sans plantage.
- Effet sur la prédiction quotidienne : non mesuré.
