"""Le repli : Claude lit le PDF, l'extension fait les écritures et les contrôle.

Les règles d'écriture sont celles du chemin natif (backend) ; le contrôle
compare ce que Claude a lu aux totaux imprimés qu'il a transmis. Un fichier
dont le contrôle échoue, ou ne peut se faire, est exclu du lot, sauf si
l'utilisateur demande de le forcer.
"""

from __future__ import annotations

import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pypdfium2 as pdfium
from pydantic import BaseModel, Field

from compta_helper_mcp.comptes import Comptes
from compta_helper_mcp.ecritures import Ligne, Piece
from compta_helper_mcp.natif import ResultatFichier

CENTIME = Decimal("0.01")
MAX_PAGES = 10


class OperationLue(BaseModel):
    date: str = Field(description="Date de l'opération, jj/mm/aaaa.")
    libelle: str = Field(description="Libellé tel qu'imprimé.")
    debit: str | None = Field(None, description="Montant au débit du relevé (sortie), ou vide.")
    credit: str | None = Field(None, description="Montant au crédit du relevé (entrée), ou vide.")


class ReleveLu(BaseModel):
    operations: list[OperationLue]
    total_debit: str | None = Field(None, description="Total des débits imprimé.")
    total_credit: str | None = Field(None, description="Total des crédits imprimé.")
    solde_debut: str | None = Field(
        None, description="Ancien solde imprimé : positif s'il est créditeur, précédé de - s'il est débiteur."
    )
    solde_fin: str | None = Field(
        None, description="Nouveau solde imprimé : positif s'il est créditeur, précédé de - s'il est débiteur."
    )


class EffetLu(BaseModel):
    tireur: str
    reference: str = ""
    montant: str


class RemiseLue(BaseModel):
    date_reglement: str = Field(description="Date de règlement de la remise, jj/mm/aaaa.")
    total: str | None = Field(description="Total imprimé de la remise, ou vide s'il n'y en a pas.")
    effets: list[EffetLu]


class LcrLue(BaseModel):
    remises: list[RemiseLue]


def montant(texte: str) -> Decimal:
    brut = re.sub(r"[\s  €]|EUR", "", str(texte or ""), flags=re.IGNORECASE)
    if brut.startswith(("-", "+")) or not re.fullmatch(r"[0-9.,]+", brut or "x"):
        raise ValueError(f"Montant « {texte} » illisible : un nombre positif est attendu.")
    if "," in brut and "." in brut:
        decimal_sep = "," if brut.rfind(",") > brut.rfind(".") else "."
        milliers = "." if decimal_sep == "," else ","
        brut = brut.replace(milliers, "")
    else:
        decimal_sep = "," if "," in brut else "."
    if brut.count(decimal_sep) > 1:
        if decimal_sep == "." and "," not in str(texte):
            brut = brut.replace(".", "")  # 1.234.567 : points de milliers
        else:
            raise ValueError(f"Montant « {texte} » illisible.")
    try:
        valeur = Decimal(brut.replace(",", "."))
    except InvalidOperation:
        raise ValueError(f"Montant « {texte} » illisible.") from None
    if valeur.as_tuple().exponent < -2:
        raise ValueError(
            f"Montant « {texte} » illisible : 2 décimales au plus (recopier le montant imprimé)."
        )
    return valeur.quantize(CENTIME)


def solde(texte: str) -> Decimal:
    """Un solde peut être débiteur : signe - accepté, contrairement aux montants."""
    brut = str(texte or "").strip()
    if brut.startswith("-"):
        return -montant(brut[1:])
    return montant(brut.removeprefix("+"))


def date_lue(texte: str) -> date:
    for forme in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(texte).strip(), forme).date()
        except ValueError:
            continue
    raise ValueError(f"Date « {texte} » illisible : jj/mm/aaaa attendu.")


def _facultatif(texte: str | None) -> Decimal | None:
    return montant(texte) if texte not in (None, "") else None


def _statut(ok: bool, forcer: bool) -> str:
    return "ok" if ok else ("force" if forcer else "exclu")


def pieces_releve(lu: ReleveLu, comptes: Comptes, chemin: Path, forcer: bool) -> ResultatFichier:
    pieces: list[Piece] = []
    total_debit = total_credit = Decimal(0)
    for numero, op in enumerate(lu.operations, start=1):
        debit, credit = _facultatif(op.debit) or Decimal(0), _facultatif(op.credit) or Decimal(0)
        if (debit > 0) == (credit > 0):
            raise ValueError(
                f"Relevé {chemin.name}, opération {numero} ({op.libelle}) : "
                "il faut un montant au débit ou au crédit, pas les deux ni aucun."
            )
        jour = date_lue(op.date)
        if debit > 0:  # sortie : banque au crédit, attente au débit
            piece = [Ligne(jour, comptes.banque, op.libelle, Decimal(0), debit),
                     Ligne(jour, comptes.attente, op.libelle, debit, Decimal(0))]
        else:  # entrée : banque au débit, attente au crédit
            piece = [Ligne(jour, comptes.banque, op.libelle, credit, Decimal(0)),
                     Ligne(jour, comptes.attente, op.libelle, Decimal(0), credit)]
        pieces.append(piece)
        total_debit += debit
        total_credit += credit

    imprime_debit, imprime_credit = _facultatif(lu.total_debit), _facultatif(lu.total_credit)
    debut = solde(lu.solde_debut) if lu.solde_debut not in (None, "") else None
    fin = solde(lu.solde_fin) if lu.solde_fin not in (None, "") else None
    if imprime_debit is not None and imprime_credit is not None:
        ecarts = []
        if total_debit != imprime_debit:
            ecarts.append(f"débit {total_debit - imprime_debit:+.2f}")
        if total_credit != imprime_credit:
            ecarts.append(f"crédit {total_credit - imprime_credit:+.2f}")
        ok = not ecarts
        controle = "totaux contrôlés" if ok else "écart " + ", ".join(ecarts)
    elif debut is not None and fin is not None:
        ecart = (total_credit - total_debit) - (fin - debut)
        ok = ecart == 0
        controle = "soldes contrôlés" if ok else f"écart sur les soldes {ecart:+.2f}"
    else:
        ok, controle = False, "aucun total imprimé transmis"
    return ResultatFichier(
        chemin=chemin, type_document="releve", banque=None, source="claude",
        statut=_statut(ok, forcer), pieces=pieces, controle=f"lu par Claude — {controle}",
    )


def pieces_lcr(lu: LcrLue, comptes: Comptes, chemin: Path, forcer: bool) -> ResultatFichier:
    pieces: list[Piece] = []
    problemes: list[str] = []
    for numero, remise in enumerate(lu.remises, start=1):
        jour = date_lue(remise.date_reglement)
        piece: Piece = []
        somme = Decimal(0)
        for effet in remise.effets:
            valeur = montant(effet.montant)
            libelle = " ".join(p for p in ("LCR", effet.tireur.strip(), effet.reference.strip()) if p)
            piece.append(Ligne(jour, comptes.attente, libelle, valeur, Decimal(0)))
            somme += valeur
        total = _facultatif(remise.total)
        # Lu par Claude, au centime près : pas de tolérance (elle ne sert qu'aux
        # arrondis des parsers natifs). Le pivot est toujours la somme des effets,
        # pour que la pièce reste équilibrée, même forcée.
        if total is None:
            problemes.append(f"remise {numero} sans total imprimé")
        elif somme != total:
            problemes.append(f"remise {numero} : effets {somme:.2f} pour un total de {total:.2f}")
        piece.append(
            Ligne(jour, comptes.pivot, f"LCR TOTAL {jour:%d/%m/%Y}", Decimal(0), somme)
        )
        pieces.append(piece)
    ok = not problemes
    controle = "total de chaque remise contrôlé" if ok else "; ".join(problemes)
    return ResultatFichier(
        chemin=chemin, type_document="lcr", banque=None, source="claude",
        statut=_statut(ok, forcer), pieces=pieces, controle=f"lu par Claude — {controle}",
    )


def pages_en_images(chemin: Path, pages: list[int] | None, largeur: int = 1600) -> list[bytes]:
    document = pdfium.PdfDocument(str(chemin))
    try:
        nombre = len(document)
        voulues = pages or list(range(1, nombre + 1))
        if len(voulues) > MAX_PAGES:
            raise ValueError(
                f"{len(voulues)} pages demandées : au plus {MAX_PAGES} par appel, "
                "demander la suite avec le paramètre pages."
            )
        images = []
        for numero in voulues:
            if not 1 <= numero <= nombre:
                raise ValueError(f"Le PDF a {nombre} page(s) : pas de page {numero}.")
            page = document[numero - 1]
            echelle = largeur / max(page.get_width(), 1)
            tampon = io.BytesIO()
            page.render(scale=echelle).to_pil().save(tampon, format="PNG")
            images.append(tampon.getvalue())
        return images
    finally:
        document.close()
