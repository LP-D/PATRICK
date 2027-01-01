-- ADR 0060 : l'AUC regroupée et ses p-values changent de méthode (chaque score comparé aux seuls scores passés). Table dérivée, propre à chaque
-- PC : on la vide pour que la prochaine nuit la recalcule, au lieu de garder jusqu'à 7 jours des paires « significatives » de l'ancien test.
DELETE FROM pooled_signal;
