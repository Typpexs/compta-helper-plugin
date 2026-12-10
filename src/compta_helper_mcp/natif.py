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
from compta_helper_mcp.backend.services.native_bank_statement_service import (
    NativeBankStatementService,
)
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
