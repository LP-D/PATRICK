# Volatilité, options et séries temporelles : 25 idées mesurées (VO1 à VO25, 2026-12-26)

## Protocole, fixé avant la première mesure

- **Panel** : AAPL, JPM, XOM, MC.PA (actions), XLF, EEM (ETF), CL=F, HG=F (matières), EURUSD=X, USDJPY=X (devises), TLT, LQD (obligations),
  BTC_USD, ETH_USD (crypto). Barres quotidiennes depuis 2005, ou depuis le début de la cotation.
- **Ce qui est prévu** : la variance du lendemain. La vérité approchée est la variance de séance de Garman-Klass plus le carré de l'écart de nuit.
  Une barre sans amplitude (haut = bas) est écartée.
- **Hors échantillon** : 1 000 jours d'apprentissage, fenêtre expansive, réestimation tous les 250 jours (500 pour VO4 et VO5, plus lents).
- **Références** : HAR sur le log de la variance (gagnant des mesures passées) et GARCH(1,1). Un modèle ajusté sur les rendements est ramené à
  l'échelle de la mesure par un rapport de moyennes calculé sur le passé.
- **Jugement** : QLIKE moyen, test de Diebold-Mariano à 10 retards sur l'écart moyen du panel par date, correction de Benjamini-Hochberg sur tous les
  modèles comparés au HAR.
- **Gardé** si l'écart moyen est favorable, si la p-value corrigée est sous 5 % et si au moins deux tiers des actifs s'améliorent. Sinon **sans avantage**.
- Un seul réglage par modèle, aucun choisi sur le résultat.
