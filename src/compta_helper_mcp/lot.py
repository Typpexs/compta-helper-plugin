"""Le lot : tous les fichiers d'une demande, jusqu'au Ctrl+V dans ACD.

Un lot reste ouvert sur plusieurs appels : traitement natif, puis repli lu
par Claude, puis finalisation. Le presse-papier n'est rempli qu'une fois, à la
finalisation, avec tout le lot.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

from compta_helper_mcp.acd import lignes_acd, serialiser
from compta_helper_mcp.comptes import Comptes
from compta_helper_mcp.detection import TypeDemande, inspecter
from compta_helper_mcp.ecritures import Piece
from compta_helper_mcp.natif import ResultatFichier, a_lire, traiter_lcr, traiter_releve
from compta_helper_mcp.presse_papier import copier

INCLUS = ("ok", "force", "vide")


def _cle(chemin: Path) -> str:
    """Identité d'un fichier, aux majuscules près (Windows) et au chemin relatif près."""
    try:
        return os.path.normcase(chemin.resolve())
    except OSError:
        return os.path.normcase(str(chemin))


def _meme_fichier(a: Path, b: Path) -> bool:
    return _cle(a) == _cle(b)


def lister_pdf(chemin: Path) -> list[Path]:
    if not chemin.exists():
        raise ValueError(f"Chemin introuvable : {chemin}")
    if chemin.is_file():
        if chemin.suffix.lower() != ".pdf":
            raise ValueError(f"{chemin.name} n'est pas un PDF.")
        return [chemin]
    return sorted(
        (p for p in chemin.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"),
        key=lambda p: p.name,
    )


@dataclass(slots=True)
class Lot:
    comptes: Comptes
    resultats: list[ResultatFichier] = field(default_factory=list)

    def en_attente(self) -> list[Path]:
        return [r.chemin for r in self.resultats if r.statut == "a_lire"]

    def remplacer(self, resultat: ResultatFichier) -> None:
        index = self._index(resultat.chemin)
        if index is None:
            self.resultats.append(resultat)  # PDF glissé dans le chat, inconnu du lot
            return
        existant = self.resultats[index]
        resultat.chemin = existant.chemin
        resultat.banque = resultat.banque or existant.banque
        self.resultats[index] = resultat

    def _index(self, chemin: Path) -> int | None:
        for index, existant in enumerate(self.resultats):
            if _meme_fichier(existant.chemin, chemin):
                return index
        if chemin.parent != Path("."):
            return None
        par_nom = [i for i, r in enumerate(self.resultats) if r.chemin.name == chemin.name]
        if len(par_nom) > 1:
            raise ValueError(
                f"Le lot contient plusieurs fichiers nommés {chemin.name} : donner le chemin complet."
            )
        return par_nom[0] if par_nom else None

    def pieces_incluses(self) -> list[Piece]:
        return [p for r in self.resultats if r.statut in INCLUS for p in r.pieces]

    def resume(self) -> dict:
        return {
            "comptes": {
                "attente": self.comptes.attente,
                "pivot": self.comptes.pivot,
                "banque": self.comptes.banque,
            },
            "fichiers": [
                {
                    "fichier": r.chemin.name,
                    "chemin": str(r.chemin),
                    "type": r.type_document,
                    "banque": r.banque,
                    "source": r.source,
                    "statut": r.statut,
                    "pieces": len(r.pieces),
                    "controle": r.controle,
                    "message": r.message,
                }
                for r in self.resultats
            ],
            "a_lire": [str(p) for p in self.en_attente()],
        }


class Atelier:
    """L'état du serveur : le lot ouvert et le dernier lot finalisé."""

    def __init__(self) -> None:
        self.lot: Lot | None = None
        self.dernier_texte: str | None = None
        self.dernier_fichier: Path | None = None

    def traiter(
        self,
        chemins: list[Path],
        type_demande: TypeDemande,
        comptes: Comptes,
        lot_ouvert: Literal["refuser", "ajouter", "remplacer"] = "refuser",
    ) -> dict:
        """Ouvre un lot. Sans chemin : lot vide, pour des PDF glissés dans le chat."""
        if self.lot is not None and lot_ouvert == "refuser":
            raise ValueError(
                "Un lot est déjà ouvert (" + ", ".join(r.chemin.name for r in self.lot.resultats)
                + "). Demander à l'utilisateur s'il faut ajouter ces fichiers au lot "
                "(lot_ouvert: ajouter) ou abandonner le lot en cours (lot_ouvert: remplacer)."
            )
        deja = self.lot.resultats if self.lot is not None and lot_ouvert == "ajouter" else []
        # Une clé par fichier : sur un lecteur réseau, chaque resolve() coûte un aller-retour.
        vus = {_cle(r.chemin) for r in deja}
        pdfs: list[Path] = []
        for pdf in (p for chemin in chemins for p in lister_pdf(chemin)):
            cle = _cle(pdf)
            if cle not in vus:
                vus.add(cle)
                pdfs.append(pdf)
        if chemins and not pdfs and not deja:
            raise ValueError("Aucun PDF trouvé dans " + ", ".join(str(c) for c in chemins))
        remplace = self.lot is not None and lot_ouvert == "remplacer"
        if deja:
            comptes = self.lot.comptes  # un lot = un seul jeu de comptes
        nouveaux = [self._un_fichier(pdf, type_demande, comptes) for pdf in pdfs]
        self.lot = Lot(comptes, [*deja, *nouveaux])
        return {"lot_precedent_remplace": remplace, **self.lot.resume()}

    @staticmethod
    def _un_fichier(pdf: Path, type_demande: TypeDemande, comptes: Comptes) -> ResultatFichier:
        try:
            inspection = inspecter(pdf, type_demande)
        except Exception as erreur:  # noqa: BLE001 — PDF corrompu, protégé, illisible
            return a_lire(pdf, None, f"PDF illisible par pdfplumber : {erreur}")
        try:
            if inspection.type_document == "lcr":
                return traiter_lcr(pdf, inspection, comptes)
            return traiter_releve(pdf, inspection, comptes)
        except Exception as erreur:  # noqa: BLE001 — un fichier ne fait pas tomber le lot
            return a_lire(pdf, inspection, f"Erreur inattendue du parser : {erreur}")

    def _lot_ouvert(self) -> Lot:
        if self.lot is None:
            raise ValueError("Il n'y a aucun lot ouvert : appeler d'abord traiter.")
        return self.lot

    def ajouter(self, resultat: ResultatFichier) -> dict:
        lot = self._lot_ouvert()
        lot.remplacer(resultat)
        return lot.resume()

    def finaliser(self, dossier_sortie: Path | None, abandonner_en_attente: bool) -> dict:
        lot = self._lot_ouvert()
        attente = lot.en_attente()
        if attente and not abandonner_en_attente:
            raise ValueError(
                "Fichiers encore à lire : " + ", ".join(p.name for p in attente)
                + ". Les lire et les transmettre, ou finaliser en les abandonnant."
            )
        for resultat in lot.resultats:
            if resultat.statut == "a_lire":
                resultat.statut = "exclu"
        pieces = lot.pieces_incluses()
        if not pieces:
            self.lot = None
            return {
                **lot.resume(), "lignes": 0, "pieces": 0, "total_debit": "0.00",
                "total_credit": "0.00", "fichier_acd": None, "presse_papier": "rien à copier",
                "exclus": [r.chemin.name for r in lot.resultats if r.statut == "exclu"],
                "forces": [],
            }
        texte = serialiser(lignes_acd(pieces))
        dossier = self._dossier(dossier_sortie, lot)
        dossier.mkdir(parents=True, exist_ok=True)
        fichier = dossier / f"ecritures_acd_{datetime.now():%Y%m%d-%H%M%S}.txt"
        fichier.write_bytes(texte.encode("utf-8"))
        copier(texte)
        self.dernier_texte, self.dernier_fichier, self.lot = texte, fichier, None
        lignes = [l for p in pieces for l in p]
        return {
            **lot.resume(),
            "lignes": len(lignes),
            "pieces": len(pieces),
            "total_debit": f"{sum((l.debit for l in lignes), Decimal(0)):.2f}",
            "total_credit": f"{sum((l.credit for l in lignes), Decimal(0)):.2f}",
            "fichier_acd": str(fichier),
            "presse_papier": "copié",
            "exclus": [r.chemin.name for r in lot.resultats if r.statut == "exclu"],
            "forces": [r.chemin.name for r in lot.resultats if r.statut == "force"],
        }

    @staticmethod
    def _dossier(dossier_sortie: Path | None, lot: Lot) -> Path:
        if dossier_sortie is not None:
            return dossier_sortie
        for resultat in lot.resultats:
            if resultat.chemin.parent.is_dir() and resultat.chemin.is_absolute():
                return resultat.chemin.parent
        return Path.home() / "Downloads"

    def recopier(self, fichier: Path | None) -> dict:
        if fichier is not None:
            texte = fichier.read_bytes().decode("utf-8")
        elif self.dernier_texte is not None:
            texte, fichier = self.dernier_texte, self.dernier_fichier
        else:
            raise ValueError("Il n'y a aucun lot finalisé à recopier dans cette session.")
        copier(texte)
        return {"lignes": texte.count("\r\n"), "fichier_acd": str(fichier), "presse_papier": "copié"}
