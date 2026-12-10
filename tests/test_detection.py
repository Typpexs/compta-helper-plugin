from pathlib import Path

import pypdfium2 as pdfium
import pytest

from compta_helper_mcp.detection import inspecter, normaliser, type_auto


def test_normaliser():
    assert normaliser("Crédit  Agricole\nDATE D'ARRÊTÉ") == "credit agricole date d'arrete"


def test_type_auto_exige_une_signature_de_type():
    assert type_auto("credit agricole releve de compte") == "releve"
    assert type_auto("credit agricole date de reglement nom du tireur") == "lcr"
    assert type_auto("societe generale releve de lettres de change") == "lcr"
    assert type_auto("ccf releve carte debit differe") == "lcr"


def test_pdf_sans_texte_est_un_scan(tmp_path: Path):
    pdf = pdfium.PdfDocument.new()
    pdf.new_page(595, 842)
    chemin = tmp_path / "vide.pdf"
    pdf.save(chemin)
    inspection = inspecter(chemin, "auto")
    assert inspection.nature == "scan"
    assert inspection.banque is None


@pytest.mark.local_pdf
@pytest.mark.backend
def test_detection_lcr_identique_au_backend(backend_src, pdfs_locaux):
    from backend_compta_helper.services.lcr_analysis import LcrInspectionService

    service = LcrInspectionService()
    for pdf in pdfs_locaux("*.pdf"):
        attendu = service.inspect(pdf)
        obtenu = inspecter(pdf, "lcr")
        assert obtenu.banque == attendu.detected_bank_key, pdf.name
        assert (obtenu.nature == "natif") == (attendu.pdf_nature == "native"), pdf.name
        assert obtenu.type_document == "lcr"


@pytest.mark.local_pdf
@pytest.mark.backend
def test_detection_releve_identique_au_backend(backend_src, pdfs_locaux):
    from backend_compta_helper.services.bank_statement_analysis import PdfInspectionService

    service = PdfInspectionService()
    for pdf in pdfs_locaux("releve*.pdf"):
        attendu = service.inspect(pdf)
        obtenu = inspecter(pdf, "releve")
        assert obtenu.banque == attendu.detected_bank_key, pdf.name
        assert (obtenu.nature == "natif") == (attendu.pdf_nature == "native"), pdf.name
