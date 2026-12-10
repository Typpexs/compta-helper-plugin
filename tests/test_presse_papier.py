import sys

import pytest

from compta_helper_mcp.presse_papier import copier, lire


@pytest.mark.windows
@pytest.mark.skipif(sys.platform != "win32", reason="presse-papier Windows")
def test_presse_papier_unicode():
    texte = "01/12/2026\t1\t471000\tLCR Pharmacie Étoile «€»\t\t10.00\t0.00\r\n"
    copier(texte)
    assert lire() == texte
