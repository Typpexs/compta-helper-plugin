"""Les trois comptes d'un lot."""

from __future__ import annotations

import re
from dataclasses import dataclass

_COMPTE = re.compile(r"[0-9A-Za-z]+")


@dataclass(frozen=True, slots=True)
class Comptes:
    attente: str = "471000"
    pivot: str = "472000"
    banque: str = "512000"

    @classmethod
    def valider(
        cls,
        attente: str | None,
        pivot: str | None,
        banque: str | None,
        *,
        defaut: Comptes,
    ) -> Comptes:
        return cls(
            attente=_compte("attente", attente, defaut.attente),
            pivot=_compte("pivot", pivot, defaut.pivot),
            banque=_compte("banque", banque, defaut.banque),
        )


def _compte(nom: str, valeur: str | None, defaut: str) -> str:
    texte = (valeur or "").strip()
    if not texte:
        return defaut
    if not _COMPTE.fullmatch(texte):
        raise ValueError(
            f"Compte {nom} « {texte} » invalide : seulement des chiffres et des lettres, sans espace."
        )
    return texte
