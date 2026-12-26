"""Relais : ce module est devenu `patrick.data.symbol_history` (le calcul n'importe plus l'interface pour lire un cours).

L'ancien nom désigne le MÊME module, pas une copie : une valeur remplacée par un test sous un nom l'est aussi sous l'autre.
"""
import sys

from patrick.data import symbol_history
from patrick.data.symbol_history import *

sys.modules[__name__] = symbol_history
