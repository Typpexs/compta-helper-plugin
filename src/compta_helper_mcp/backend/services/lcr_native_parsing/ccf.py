# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from compta_helper_mcp.backend.services.lcr_native_parsing.generic import GenericNativeLcrParser


class CcfNativeCbParser(GenericNativeLcrParser):
    parser_key = "ccf_native_lcr_parser"
    parser_version = "2.0"
    detected_bank_key = "ccf"
