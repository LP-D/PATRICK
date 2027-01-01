"""Variables du pipeline."""
# A3 : GJR-GARCH, APARCH et HAR-RV rejoignent le registre de `vol_models` sans modifier ce fichier (empreinte du cache inchangée).
# C10/A6 (200 idées) : filtre de Kalman des runs neufs, même principe (empreinte propre, cache de variables inchangé).
# Exposant de Hurst calculé d'un bloc (mêmes valeurs au bit près) : remplace `spike.rolling_hurst` sans modifier `spike.py`.
# Ancien filtre de Kalman calculé sans pykalman (mêmes valeurs au bit près) : remplace `vol_models.kalman_filtered_level`, idem.
# Filtres de Kalman des runs neufs calculés sans la passe de pykalman (mêmes valeurs au bit près) : remplace `kalman_variants._filtered`, idem.
# Filtre causal du HMM compilé (écarts d'arrondi seulement) : remplace la boucle de `vol_models` et de `regime_detection`, idem.
# Filtre à particules aux boucles compilées (mêmes valeurs au bit près) : remplace `spike.particle_filter_vol`, idem.
from patrick.features import hmm_fast as _hmm_fast  # noqa: F401
from patrick.features import hurst_fast as _hurst_fast  # noqa: F401
from patrick.features import kalman_fast as _kalman_fast  # noqa: F401
from patrick.features import kalman_variants as _kalman_variants  # noqa: F401
from patrick.features import kalman_variants_fast as _kalman_variants_fast  # noqa: F401
from patrick.features import particle_fast as _particle_fast  # noqa: F401
from patrick.features import vol_models_extra as _vol_models_extra  # noqa: F401
