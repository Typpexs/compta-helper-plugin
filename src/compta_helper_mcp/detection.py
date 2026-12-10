"""Ce qu'est un PDF : natif ou scan, relevé ou LCR, et de quelle banque.

Règles reprises du backend : services/bank_statement_analysis.py
(_classify_page, _classify_document, _detect_bank_key, _normalize_text) et
services/lcr_analysis.py (detect_bank_key, _extract_normalized_text). Le type
de document, que le backend faisait choisir à l'utilisateur, est deviné ici
quand on le demande en « auto ».
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import pdfplumber

from compta_helper_mcp.backend.services.bank_statement_native_parsing.registry import (
    build_native_bank_registry,
)
from compta_helper_mcp.backend.services.lcr_native_parsing.registry import (
    build_lcr_native_parser_registry,
)

TypeDocument = Literal["releve", "lcr"]
TypeDemande = Literal["releve", "lcr", "auto"]

# Le nom de la banque figure aussi sur ses relevés : seul un mot propre aux LCR
# fait d'un PDF une LCR. Les mots des relevés carte (« debit differe »,
# « releve carte », « tireur ») apparaissent aussi dans les libellés d'un relevé
# de compte : ils ne comptent que si le PDF n'a pas l'allure d'un relevé de compte.
SIGNATURES_LCR = (
    "date de reglement",
    "lettre de change",
    "lettres de change",
    "nom du tireur",
)
SIGNATURES_CARTE = ("releve carte", "debit differe", "tireur")
SIGNATURES_RELEVE = ("ancien solde", "nouveau solde", "solde crediteur", "solde debiteur", "solde au")


@dataclass(slots=True)
class Inspection:
    nature: Literal["natif", "scan"]
    texte_normalise: str
    type_document: TypeDocument | None
    banque: str | None


def normaliser(texte: str) -> str:
    decompose = unicodedata.normalize("NFKD", texte or "")
    sans_accents = "".join(c for c in decompose if not unicodedata.combining(c))
    ascii_seul = sans_accents.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", ascii_seul).strip().lower()


def type_auto(texte_normalise: str) -> TypeDocument:
    if any(s in texte_normalise for s in SIGNATURES_LCR):
        return "lcr"
    if any(s in texte_normalise for s in SIGNATURES_RELEVE):
        return "releve"
    return "lcr" if any(s in texte_normalise for s in SIGNATURES_CARTE) else "releve"


def inspecter(chemin: Path, type_demande: TypeDemande) -> Inspection:
    textes: list[str] = []
    textes_layout: list[str] = []
    types_pages: list[str] = []
    total_caracteres = 0
    total_mots = 0
    with pdfplumber.open(str(chemin)) as pdf:
        for page in pdf.pages:
            texte = page.extract_text() or ""
            textes.append(texte)
            textes_layout.append(page.extract_text(layout=True) or texte)
            caracteres = len(re.sub(r"\s+", "", texte))
            mots = len(page.extract_words() or [])
            types_pages.append(_type_page(page, caracteres, mots))
            total_caracteres += caracteres
            total_mots += mots

    nature = "natif" if _document_natif(types_pages, total_caracteres, total_mots) else "scan"
    texte_normalise = normaliser(" ".join(textes))
    texte_layout = normaliser(" ".join(textes_layout))
    # Certaines LCR (Crédit Agricole) n'ont de mots lisibles qu'en mode layout.
    type_document: TypeDocument = (
        type_auto(f"{texte_normalise} {texte_layout}") if type_demande == "auto" else type_demande
    )
    if type_document == "lcr":
        banque = _banque_lcr(texte_layout)
    else:
        banque = _banque_releve(texte_normalise)
    return Inspection(nature, texte_normalise, type_document, banque)


def _type_page(page: pdfplumber.page.Page, caracteres: int, mots: int) -> str:
    if caracteres >= 200 and mots >= 40:
        return "native"
    largeur = float(page.width or 0.0)
    hauteur = float(page.height or 0.0)
    surface = max(largeur * hauteur, 1.0)
    images = page.images or []
    ratios = []
    for image in images:
        w = float(image.get("width") or max(float(image.get("x1", 0)) - float(image.get("x0", 0)), 0))
        h = float(
            image.get("height") or max(float(image.get("bottom", 0)) - float(image.get("top", 0)), 0)
        )
        ratios.append((w * h) / surface if w > 0 and h > 0 else 0.0)
    pleine_page = max(ratios, default=0.0) >= 0.7
    format_page = (largeur / hauteur) if largeur and hauteur else 0.0
    if images or pleine_page:
        if caracteres <= 20 and pleine_page:
            if len(images) > 1 or format_page < 0.6 or format_page > 0.85:
                return "photo"
            return "scan_clean"
        if caracteres <= 120:
            return "scan_degraded"
    return "unknown"


def _document_natif(types_pages: list[str], caracteres: int, mots: int) -> bool:
    types = set(types_pages)
    if not types:
        return False
    if types == {"native"} and caracteres >= 300 and mots >= 60:
        return True
    return types <= {"native", "unknown"} and "native" in types and caracteres >= 300


def _banque_releve(texte_normalise: str) -> str | None:
    for spec in build_native_bank_registry():
        if all(s in texte_normalise for s in spec.signatures[:1]):
            return spec.key
        if sum(1 for s in spec.signatures if s in texte_normalise) >= 2:
            return spec.key
    return None


def _banque_lcr(texte_normalise: str) -> str | None:
    meilleure: str | None = None
    meilleur_rang: tuple[int, int] | None = None
    for spec in build_lcr_native_parser_registry():
        trouvees = sum(1 for s in spec.signatures if s in texte_normalise)
        nomme_la_banque = bool(spec.signatures) and spec.signatures[0] in texte_normalise
        if not nomme_la_banque and trouvees < 2:
            continue
        rang = (1 if nomme_la_banque else 0, trouvees)
        if meilleur_rang is None or rang > meilleur_rang:
            meilleure, meilleur_rang = spec.key, rang
    return meilleure
