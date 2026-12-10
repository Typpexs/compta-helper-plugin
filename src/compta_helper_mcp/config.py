"""Réglages de l'extension, reçus par variables d'environnement (user_config)."""

from __future__ import annotations

import os
import re
from pathlib import Path

from compta_helper_mcp.comptes import Comptes

_PLACEHOLDER = re.compile(r"\$\{[\w.]+\}")


def clean(valeur: str | None) -> str | None:
    """Une option laissée vide peut arriver vide ou non remplacée."""
    if valeur is None or not valeur.strip() or _PLACEHOLDER.fullmatch(valeur.strip()):
        return None
    return valeur.strip()


def comptes_par_defaut() -> Comptes:
    return Comptes.valider(
        clean(os.environ.get("COMPTA_COMPTE_ATTENTE")),
        clean(os.environ.get("COMPTA_COMPTE_PIVOT")),
        clean(os.environ.get("COMPTA_COMPTE_BANQUE")),
        defaut=Comptes(),
    )


def dossier_sortie() -> Path | None:
    valeur = clean(os.environ.get("COMPTA_DOSSIER_SORTIE"))
    return Path(valeur) if valeur else None
