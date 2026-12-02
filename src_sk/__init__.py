"""Modulárny nástroj UnityAutoTranslateSlovak na bezpečnú extrakciu, validáciu a import prekladov."""

from .modely_a_stav import (
    ChybaPrekladaca,
    KonfiguraciaPrekladu,
    RezimBehu,
    StavPracovnehoPriecinka,
    ZaznamObjektu,
    zisti_stav_priecinka,
)

__version__ = "1.0.0"

__all__ = [
    "ChybaPrekladaca",
    "KonfiguraciaPrekladu",
    "RezimBehu",
    "StavPracovnehoPriecinka",
    "ZaznamObjektu",
    "__version__",
    "zisti_stav_priecinka",
]
