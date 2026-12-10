"""Fixtures pour comparer l'extension au backend, sur des PDF présents en local.

Rien ici ne versionne de PDF client : les dossiers viennent de COMPTA_PDF_DIRS
(séparés par « ; ») et le code du backend de COMPTA_BACKEND_SRC. Les tests
qui en ont besoin sont sautés quand ils sont absents.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

BACKEND_SRC = Path("C:/Users/MARTIN/Work/backend-compta-helper/src")
PDF_DIRS = ""  # COMPTA_PDF_DIRS="dossier1;dossier2" pour tester sur de vrais PDF


@pytest.fixture(scope="session")
def backend_src() -> Path:
    src = Path(os.environ.get("COMPTA_BACKEND_SRC", BACKEND_SRC))
    if not (src / "backend_compta_helper").is_dir():
        pytest.skip(f"code du backend absent : {src}")
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    return src


@pytest.fixture(scope="session")
def pdfs_locaux():
    dossiers = [Path(d) for d in os.environ.get("COMPTA_PDF_DIRS", PDF_DIRS).split(";") if d]

    def lister(motif: str) -> list[Path]:
        trouves = sorted(
            p for d in dossiers if d.is_dir() for p in d.glob(motif) if p.suffix.lower() == ".pdf"
        )
        if not trouves:
            pytest.skip(f"aucun PDF local pour {motif}")
        return trouves

    return lister
