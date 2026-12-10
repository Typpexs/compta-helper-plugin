import json
from typing import Any

import pypdfium2 as pdfium
import pytest
from mcp import Client

from compta_helper_mcp import lot as module_lot
from compta_helper_mcp.lot import Atelier
from compta_helper_mcp.server import build

pytestmark = pytest.mark.asyncio

OUTILS = {"comptes", "lister_pdf", "traiter", "lire_pages", "ajouter_releve_lu",
          "ajouter_lcr_lue", "finaliser", "recopier"}


async def call(server: Any, tool: str, **arguments: Any) -> tuple[bool, Any]:
    async with Client(server) as client:
        result = await client.call_tool(tool, arguments)
    text = result.content[0].text if result.content[0].type == "text" else None
    if result.is_error or text is None:
        return result.is_error, result.content
    return False, json.loads(text)


@pytest.fixture
def copies(monkeypatch):
    vus: list[str] = []
    monkeypatch.setattr(module_lot, "copier", vus.append)
    return vus


def _scan(chemin):
    pdf = pdfium.PdfDocument.new()
    pdf.new_page(595, 842)
    pdf.save(chemin)
    return chemin


async def test_outils_exposes():
    async with Client(build()) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == OUTILS
    assert tools["lister_pdf"].annotations.read_only_hint is True
    assert tools["finaliser"].annotations.read_only_hint is False


async def test_finaliser_sans_lot():
    failed, text = await call(build(), "finaliser")
    assert failed and "aucun lot" in text[0].text


async def test_compte_invalide(tmp_path):
    failed, text = await call(build(), "traiter", chemins=[str(tmp_path)], compte_banque="51 2")
    assert failed and "banque" in text[0].text


async def test_comptes_par_defaut(monkeypatch):
    monkeypatch.setenv("COMPTA_COMPTE_BANQUE", "512100")
    failed, data = await call(build(), "comptes")
    assert not failed and data == {"attente": "471000", "pivot": "472000", "banque": "512100"}


async def test_parcours_complet_avec_repli(tmp_path, copies):
    scan = _scan(tmp_path / "Relevé scanné.pdf")
    server = build(Atelier())
    failed, data = await call(server, "traiter", chemins=[str(tmp_path)], type_document="releve",
                              compte_banque="512100")
    assert not failed and data["a_lire"] == [str(scan)]

    async with Client(server) as client:
        images = await client.call_tool("lire_pages", {"fichier": str(scan)})
    assert not images.is_error and images.content[0].type == "image"

    failed, data = await call(server, "ajouter_releve_lu", fichier=str(scan), lecture={
        "operations": [{"date": "01/12/2026", "libelle": "CB PHARMA", "debit": "10,00"}],
        "total_debit": "10,00", "total_credit": "0,00"})
    assert not failed and data["a_lire"] == [] and data["fichiers"][0]["statut"] == "ok"

    failed, data = await call(server, "finaliser", dossier_sortie=str(tmp_path))
    assert not failed and data["lignes"] == 2 and data["presse_papier"] == "copié"
    assert copies[0].splitlines()[0] == "01/12/2026\t1\t512100\tCB PHARMA\t\t0.00\t10.00"

    failed, data = await call(server, "recopier")
    assert not failed and len(copies) == 2


async def test_lcr_lue_avec_ecart_exclue(tmp_path, copies):
    scan = _scan(tmp_path / "lcr.pdf")
    server = build(Atelier())
    await call(server, "traiter", chemins=[str(scan)], type_document="lcr")
    failed, data = await call(server, "ajouter_lcr_lue", fichier="lcr.pdf", lecture={"remises": [
        {"date_reglement": "01/12/2026", "total": "20,00",
         "effets": [{"tireur": "A", "montant": "10,00"}]}]})
    assert not failed and data["fichiers"][0]["statut"] == "exclu"


async def test_traiter_refuse_si_lot_ouvert_puis_ajoute(tmp_path, copies):
    a, b = _scan(tmp_path / "a.pdf"), _scan(tmp_path / "b.pdf")
    server = build(Atelier())
    await call(server, "traiter", chemins=[str(a)])
    failed, text = await call(server, "traiter", chemins=[str(b)])
    assert failed and "déjà ouvert" in text[0].text
    failed, data = await call(server, "traiter", chemins=[str(b)], lot_ouvert="ajouter")
    assert not failed and len(data["fichiers"]) == 2
