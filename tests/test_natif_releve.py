from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from compta_helper_mcp import natif
from compta_helper_mcp.acd import lignes_acd, serialiser
from compta_helper_mcp.backend.services.bank_statement_parsing.models import (
    ParsedBankStatement,
    ParsedBankStatementOperation,
    ParsedBankStatementTotals,
)
from compta_helper_mcp.backend.services.bank_statement_parsing.reconciliation import (
    StatementControlTotals,
)
from compta_helper_mcp.comptes import Comptes
from compta_helper_mcp.detection import Inspection, inspecter
from compta_helper_mcp.natif import traiter_releve

NATIF = Inspection("natif", "", "releve", "bnp")


def _releve(*montants: str) -> ParsedBankStatement:
    operations = [
        ParsedBankStatementOperation(
            index=i,
            operation_date=date(2026, 12, i),
            booking_date=None,
            label=f"OP {i}",
            debit=max(-Decimal(m), Decimal(0)),
            credit=max(Decimal(m), Decimal(0)),
            signed_amount=Decimal(m),
            currency="EUR",
            source_page=1,
            raw_row_text="",
        )
        for i, m in enumerate(montants, start=1)
    ]
    return ParsedBankStatement(
        document_id=uuid4(), parser_key="bnp_native_bank_statement_parser", parser_version="1",
        detected_bank_key="bnp", currency="EUR", statement_start_date=None,
        statement_end_date=None, operation_count=len(operations),
        totals=ParsedBankStatementTotals(debit=Decimal(0), credit=Decimal(0)),
        operations=operations,
    )


def _service(monkeypatch, resultat):
    def faux(self, **kwargs):
        if isinstance(resultat, Exception):
            raise resultat
        return resultat

    monkeypatch.setattr(natif.NativeBankStatementService, "_parse_statement", faux)


def test_releve_vers_pieces_avec_les_comptes_du_lot(monkeypatch):
    totaux = StatementControlTotals(validation_required=True)
    _service(monkeypatch, (_releve("-10.50", "25"), totaux))
    r = traiter_releve(Path("r.pdf"), NATIF, Comptes(attente="471100", banque="512100"))
    assert (r.statut, r.source, r.type_document, r.banque) == ("ok", "parser", "releve", "bnp")
    assert r.controle == "totaux contrôlés"
    assert [[(l.compte, l.debit, l.credit) for l in p] for p in r.pieces] == [
        [("512100", 0, Decimal("10.50")), ("471100", Decimal("10.50"), 0)],
        [("512100", Decimal("25"), 0), ("471100", 0, Decimal("25"))],
    ]
    assert r.pieces[0][0].libelle == "OP 1" and r.pieces[0][0].date == date(2026, 12, 1)


def test_releve_sans_totaux_fiables_non_verifie(monkeypatch):
    _service(monkeypatch, (_releve("-1"), StatementControlTotals()))
    r = traiter_releve(Path("r.pdf"), NATIF, Comptes())
    assert r.statut == "ok" and r.controle.startswith("non vérifié")


def test_releve_vide(monkeypatch):
    vide = _releve()
    vide.is_empty = True
    _service(monkeypatch, (vide, StatementControlTotals()))
    r = traiter_releve(Path("r.pdf"), NATIF, Comptes())
    assert r.statut == "vide" and r.pieces == []


def test_echec_parser_passe_a_lire(monkeypatch):
    _service(monkeypatch, ValueError("Native parser control totals mismatch for bnp: debit_gap=12.30"))
    r = traiter_releve(Path("r.pdf"), NATIF, Comptes())
    assert r.statut == "a_lire" and r.pieces == [] and "12.30" in r.message


def test_scan_passe_a_lire_sans_parser(monkeypatch):
    _service(monkeypatch, AssertionError("ne doit pas être appelé"))
    r = traiter_releve(Path("r.pdf"), Inspection("scan", "", "releve", "bnp"), Comptes())
    assert r.statut == "a_lire" and "scan" in r.message


def test_banque_inconnue_passe_a_lire(monkeypatch):
    _service(monkeypatch, AssertionError("ne doit pas être appelé"))
    r = traiter_releve(Path("r.pdf"), Inspection("natif", "", "releve", None), Comptes())
    assert r.statut == "a_lire" and "banque" in r.message


@pytest.mark.local_pdf
@pytest.mark.backend
def test_releve_identique_au_backend(backend_src, pdfs_locaux):
    from backend_compta_helper.services.native_bank_statement_service import (
        NativeBankStatementService as Service,
    )
    from backend_compta_helper.services.statement_exports.acd import acd_rows, serialize_acd_rows
    from backend_compta_helper.services.statement_exports.models import StatementExportOptions

    for pdf in pdfs_locaux("releve*.pdf"):
        inspection = inspecter(pdf, "releve")
        releve = Service().parse_pdf(
            document_id=uuid4(), pdf_path=pdf, detected_bank_key=inspection.banque
        )
        attendu = serialize_acd_rows(acd_rows(statement=releve, options=StatementExportOptions()))
        r = traiter_releve(pdf, inspection, Comptes())
        assert serialiser(lignes_acd(r.pieces)) == attendu, pdf.name


def test_operation_a_montant_nul_passe_a_lire(monkeypatch):
    _service(monkeypatch, (_releve("0"), StatementControlTotals()))
    r = traiter_releve(Path("r.pdf"), NATIF, Comptes())
    assert r.statut == "a_lire" and r.pieces == [] and "zero amount" in r.message
