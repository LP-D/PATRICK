# Dérive après annonce et vitesse d'absorption : deux mesures sans effet exploitable (2026-12-23)

Deux protocoles fixés avant de lire un résultat, sans recherche de réglage. Mesures en lecture seule sur la base de PATRICK, cours Yahoo.
Rien ici n'est un conseil d'achat ou de vente.

## 1. Dérive après annonce selon la surprise et la liquidité (QT46)

**Question.** Après une surprise de bénéfice par action, le cours continue-t-il dans le même sens assez longtemps pour payer les coûts, et
est-ce surtout vrai des titres peu échangés ?

**Règle.** Signe de la surprise, entrée à l'ouverture de J0+1, sortie à la clôture de J0+20 ou J0+60, couverture par l'indice. Coûts par côté :
commission 5 points de base (pb, centième de pour cent), indice 2 pb, écart achat-vente estimé avant l'annonce, plus 10 % du gap d'entrée.
Liquidité : volume en valeur comparé à la médiane des titres de même devise déjà vus à cette date.

**Échantillon.** 2 041 événements, 41 titres, 2005 à 2026. 2 020 avec surprise ; 231 écartés (heure de publication incertaine, dont les heures
fantômes de 11 h), 288 écartés (moins de 6 titres de même devise). Reste 1 501.

| Tenue | Titres | N | Brut | Coûts | Net | p (par trimestre) |
|---|---|---|---|---|---|---|
| 20 séances | peu échangés | 632 | −0,35 % | 0,99 % | −1,34 % | 0,007 |
| 20 séances | très échangés | 864 | +1,20 % | 0,90 % | +0,30 % | 0,65 |
| 60 séances | peu échangés | 630 | −2,08 % | 0,99 % | −3,07 % | 0,02 |
| 60 séances | très échangés | 864 | +1,23 % | 0,90 % | +0,33 % | 0,70 |

**Lecture.** Aucun gain net établi. Le résultat des titres peu échangés va dans le sens contraire de la littérature, et il ne faut pas le lire
comme un signal inverse : à 60 séances il vient surtout des surprises négatives (brut −7,4 % en moyenne, −1,3 % en médiane), donc de quelques
fortes remontées. L'univers se compose de 41 titres suivis aujourd'hui (AMC en fait partie) : ceux qui ont baissé puis disparu manquent. Le coût
d'emprunt pour vendre à découvert n'est pas compté.

Pour refaire la mesure : page `/resultats`, carte « Dérive selon la surprise et la liquidité, coûts compris ». Ses p-values entrent dans le
registre des tests multiples de la page.

## 2. Vitesse d'absorption d'une dépêche (QT47)

**Question.** Combien de minutes faut-il pour que la moitié de la réaction à une dépêche soit passée ?

**Méthode.** Agitation en trop : |rendement| de chaque barre de 5 minutes, rapporté à la normale du même titre à la même heure sur les 20 séances
précédentes. Fenêtre de 2 heures après l'heure de publication, témoin d'une heure avant. Intervalles par tirage de jours entiers.

**Échantillon.** 489 couples dépêche-titre depuis fin octobre, 40 titres. 297 écartés (marché fermé, ou normale pas encore connue), 56 écartés
(fenêtres qui se chevauchent). Reste 136 dépêches, 26 titres, 38 jours.

| Mesure | Valeur | Intervalle à 95 % |
|---|---|---|
| Agitation en trop, 2 h après | +15 % | 0 à +31 % |
| Agitation en trop, 1 h avant | +21 % | +6 à +37 % |
| Délai médian avant que PATRICK voie la dépêche | 107 min | |
| Suivre le mouvement déjà fait à ce moment, net de coûts (66 cas) | −0,16 % | −0,41 à +0,08 % |

**Lecture.** Demi-vie non mesurable : le cours est déjà aussi agité avant l'heure imprimée qu'après. Ces flux (FT, BBC, CNBC) racontent
des mouvements en cours plus qu'ils ne les déclenchent. Et PATRICK les voit près de deux heures plus tard. L'échantillon reste petit ; la
commande ci-dessous, sans écriture ni frais, refait la mesure sur les 60 derniers jours.

```
python -m patrick.text.absorption
```
