from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from compta_helper_mcp import natif
from compta_helper_mcp.backend.services.lcr_parsing.models import ParsedLcrDocument, ParsedLcrEntry
from compta_helper_mcp.comptes import Comptes
from compta_helper_mcp.detection import Inspection, inspecter
from compta_helper_mcp.ecritures import Ligne
from compta_helper_mcp.natif import grouper_remises, traiter_lcr

NATIF = Inspection("natif", "", "lcr", "credit_agricole")


def _ligne(compte, debit, credit):
    return Ligne(date(2026, 12, 1), compte, "x", Decimal(debit), Decimal(credit))


def test_grouper_remises():
    lignes = [
        _ligne("471000", "10", "0"), _ligne("471000", "5", "0"), _ligne("472000", "0", "15"),
        _ligne("471000", "3", "0"), _ligne("472000", "0", "3"),
    ]
    assert [len(p) for p in grouper_remises(lignes, "472000")] == [3, 2]


def test_grouper_remises_sans_total_final():
    with pytest.raises(ValueError, match="total"):
        grouper_remises([_ligne("471000", "10", "0")], "472000")


def _document(entries, vide=False):
    return ParsedLcrDocument(
        document_id=uuid4(), parser_key="credit_agricole_native_lcr_parser", parser_version="1",
        detected_bank_key="credit_agricole", settlement_date=date(2026, 12, 1),
        effect_count=0, total_amount=Decimal("15"), entries=entries, effects=[], is_empty=vide,
    )


def test_lcr_vers_pieces_avec_les_comptes_du_lot(monkeypatch):
    vus = {}

    def faux(self, *, document_id, pdf_path, detected_bank_key):
        vus["config"] = self.accounting_config
        vus["banque"] = detected_bank_key
        e = lambda compte, d, c, l: ParsedLcrEntry(date(2026, 12, 1), "", compte, l, Decimal(d), Decimal(c))
        return _document([e("471100", "10", "0", "LCR A 1"), e("471100", "5", "0", "LCR B 2"),
                          e("472100", "0", "15", "LCR TOTAL 01/12/2026")])

    monkeypatch.setattr(natif.NativeLcrService, "parse_pdf", faux)
    r = traiter_lcr(Path("l.pdf"), NATIF, Comptes(attente="471100", pivot="472100"))
    assert (vus["config"].pivot_account, vus["config"].effects_account) == ("472100", "471100")
    assert vus["banque"] == "credit_agricole"
    assert (r.statut, r.source, r.type_document) == ("ok", "parser", "lcr")
    assert len(r.pieces) == 1 and [l.libelle for l in r.pieces[0]][-1] == "LCR TOTAL 01/12/2026"


def test_lcr_banque_inconnue_utilise_le_generique(monkeypatch):
    vus = {}

    def faux(self, *, document_id, pdf_path, detected_bank_key):
        vus["banque"] = detected_bank_key
        return _document([], vide=True)

    monkeypatch.setattr(natif.NativeLcrService, "parse_pdf", faux)
    r = traiter_lcr(Path("l.pdf"), Inspection("natif", "", "lcr", None), Comptes())
    assert vus["banque"] == "" and r.statut == "vide"


def test_lcr_echec_passe_a_lire(monkeypatch):
    def faux(self, **kwargs):
        raise ValueError("settlement date not found")

    monkeypatch.setattr(natif.NativeLcrService, "parse_pdf", faux)
    r = traiter_lcr(Path("l.pdf"), NATIF, Comptes())
    assert r.statut == "a_lire" and "settlement date not found" in r.message


@pytest.mark.local_pdf
@pytest.mark.backend
def test_lcr_identique_au_backend(backend_src, pdfs_locaux):
    from backend_compta_helper.services.native_lcr_service import NativeLcrService as Service

    for pdf in pdfs_locaux("*.pdf"):
        inspection = inspecter(pdf, "lcr")
        r = traiter_lcr(pdf, inspection, Comptes())
        if inspection.nature != "natif":
            assert r.statut == "a_lire", pdf.name
            continue
        try:
            doc = Service().parse_pdf(
                document_id=uuid4(), pdf_path=pdf, detected_bank_key=inspection.banque or ""
            )
        except ValueError:
            assert r.statut == "a_lire", pdf.name
            continue
        attendu = [(e.date, e.account, e.label, e.debit, e.credit) for e in doc.entries]
        obtenu = [(l.date, l.compte, l.libelle, l.debit, l.credit) for p in r.pieces for l in p]
        assert r.statut == "ok" and obtenu == attendu, pdf.name
        assert all(sum(l.debit for l in p) == sum(l.credit for l in p) for p in r.pieces)
