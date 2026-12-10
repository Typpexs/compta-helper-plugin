"""Un PDF natif lu par les parsers du backend, rendu en pièces.

Comme dans compta-helper, le parse se fait avec les comptes par défaut
(512000 / 471000 servent de repères pour trouver la ligne banque) ; les
comptes du lot ne s'appliquent qu'aux écritures produites.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from uuid import uuid4

from compta_helper_mcp.backend.services.bank_statement_parsing.models import ParsedBankStatement
from compta_helper_mcp.backend.services.lcr_native_parsing.accounting import LcrAccountingConfig
from compta_helper_mcp.backend.services.native_bank_statement_service import (
    NativeBankStatementService,
)
from compta_helper_mcp.backend.services.native_lcr_service import NativeLcrService
from compta_helper_mcp.backend.services.statement_exports.acd_lines import (
    generic_accounting_lines_for_operation,
)
from compta_helper_mcp.backend.services.statement_exports.models import StatementExportOptions
from compta_helper_mcp.comptes import Comptes
from compta_helper_mcp.detection import Inspection
from compta_helper_mcp.ecritures import Ligne, Piece

Statut = Literal["ok", "vide", "a_lire", "exclu", "force"]


@dataclass(slots=True)
class ResultatFichier:
    chemin: Path
    type_document: Literal["releve", "lcr"] | None
    banque: str | None
    source: Literal["parser", "claude"] | None
    statut: Statut
    pieces: list[Piece] = field(default_factory=list)
    controle: str = ""
    message: str = ""


def a_lire(chemin: Path, inspection: Inspection | None, message: str) -> ResultatFichier:
    return ResultatFichier(
        chemin=chemin,
        type_document=inspection.type_document if inspection else None,
        banque=inspection.banque if inspection else None,
        source=None,
        statut="a_lire",
        message=message,
    )


def traiter_releve(chemin: Path, inspection: Inspection, comptes: Comptes) -> ResultatFichier:
    if inspection.nature == "scan":
        return a_lire(chemin, inspection, "PDF scanné : pas de texte lisible par les parsers.")
    service = NativeBankStatementService()
    if not service.is_supported(inspection.banque):
        return a_lire(chemin, inspection, "Cette banque n'est pas reconnue par les parsers de relevés.")
    try:
        releve, totaux = service._parse_statement(
            document_id=uuid4(), pdf_path=chemin, detected_bank_key=inspection.banque
        )
    except ValueError as erreur:
        return a_lire(chemin, inspection, f"Le parser {inspection.banque} a échoué : {erreur}")

    # compta-helper relisait le résultat stocké avant l'export : même aller-retour.
    releve = ParsedBankStatement.from_dict(releve.to_dict())
    resultat = ResultatFichier(
        chemin=chemin,
        type_document="releve",
        banque=inspection.banque,
        source="parser",
        statut="ok",
        controle="totaux contrôlés"
        if totaux.validation_required
        else "non vérifié (pas de totaux fiables imprimés)",
    )
    if releve.is_empty:
        resultat.statut = "vide"
        return resultat
    options = StatementExportOptions(bank_account=comptes.banque, counterparty_account=comptes.attente)
    try:
        for operation in releve.operations:
            lignes = generic_accounting_lines_for_operation(
                operation=operation, statement=releve, options=options
            )
            resultat.pieces.append(
                [Ligne(l.entry_date, l.account, l.label, l.debit, l.credit, l.ext) for l in lignes]
            )
    except ValueError as erreur:
        return a_lire(chemin, inspection, f"Écritures impossibles : {erreur}")
    return resultat


def traiter_lcr(chemin: Path, inspection: Inspection, comptes: Comptes) -> ResultatFichier:
    """Une LCR native ; banque inconnue → parser générique, comme compta-helper."""
    if inspection.nature == "scan":
        return a_lire(chemin, inspection, "PDF scanné : pas de texte lisible par les parsers.")
    service = NativeLcrService(
        accounting_config=LcrAccountingConfig(
            pivot_account=comptes.pivot, effects_account=comptes.attente
        )
    )
    try:
        document = service.parse_pdf(
            document_id=uuid4(), pdf_path=chemin, detected_bank_key=inspection.banque or ""
        )
        lignes = [Ligne(e.date, e.account, e.label, e.debit, e.credit) for e in document.entries]
        pieces = grouper_remises(lignes, comptes.pivot)
    except ValueError as erreur:
        parser = inspection.banque or "générique"
        return a_lire(chemin, inspection, f"Le parser LCR {parser} a échoué : {erreur}")
    return ResultatFichier(
        chemin=chemin,
        type_document="lcr",
        banque=inspection.banque,
        source="parser",
        statut="vide" if document.is_empty else "ok",
        pieces=[] if document.is_empty else pieces,
        controle="total de chaque remise contrôlé",
    )


def grouper_remises(lignes: list[Ligne], compte_pivot: str) -> list[Piece]:
    """Une pièce par remise : ses effets, puis la ligne total au crédit du pivot."""
    pieces: list[Piece] = []
    courante: Piece = []
    for ligne in lignes:
        courante.append(ligne)
        if ligne.compte == compte_pivot and ligne.credit > 0:
            pieces.append(courante)
            courante = []
    if courante:
        raise ValueError("des effets n'ont pas de ligne total de remise")
    return pieces
