import importlib
import pkgutil
import sys

import compta_helper_mcp.backend as backend


def test_tous_les_modules_copies_s_importent():
    for info in pkgutil.walk_packages(backend.__path__, backend.__name__ + "."):
        importlib.import_module(info.name)


def test_aucun_module_ocr_ni_serveur():
    importlib.import_module("compta_helper_mcp.backend.services.native_lcr_service")
    importlib.import_module("compta_helper_mcp.backend.services.native_bank_statement_service")
    interdits = ("sqlalchemy", "fastapi", "ocr_variant_taxonomy", "lcr_parsing.ocr")
    assert not [m for m in sys.modules if any(i in m for i in interdits)]


def test_registres_complets():
    from compta_helper_mcp.backend.services.bank_statement_native_parsing.registry import (
        build_native_bank_registry,
    )
    from compta_helper_mcp.backend.services.lcr_native_parsing.registry import (
        build_lcr_native_parser_registry,
    )

    assert len(build_native_bank_registry()) == 14
    assert {s.key for s in build_lcr_native_parser_registry()} == {
        "banque_populaire", "credit_agricole", "societe_general", "lcl", "ccf",
    }


def test_lignes_acd_extraites():
    from compta_helper_mcp.backend.services.statement_exports.acd_lines import (
        ValidationError,
        generic_accounting_lines_for_operation,
    )

    assert issubclass(ValidationError, ValueError)
    assert callable(generic_accounting_lines_for_operation)
