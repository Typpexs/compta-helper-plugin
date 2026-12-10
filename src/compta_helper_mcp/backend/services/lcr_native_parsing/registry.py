# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from dataclasses import dataclass
from typing import Type

from compta_helper_mcp.backend.services.lcr_native_parsing.base import BaseLcrParser
from compta_helper_mcp.backend.services.lcr_native_parsing.ccf import CcfNativeCbParser
from compta_helper_mcp.backend.services.lcr_native_parsing.generic import GenericNativeLcrParser
from compta_helper_mcp.backend.services.lcr_native_parsing.parsers import (
    BanquePopulaireLCRParser,
    CALCRParser,
    LCLLCRParser,
    SocieteGeneraleLCRParser,
)


@dataclass(frozen=True)
class LcrNativeParserSpec:
    key: str
    label: str
    parser_cls: Type[BaseLcrParser] | Type[GenericNativeLcrParser]
    signatures: tuple[str, ...]


def build_lcr_native_parser_registry() -> list[LcrNativeParserSpec]:
    return [
        LcrNativeParserSpec(
            key="banque_populaire",
            label="Banque Populaire",
            parser_cls=BanquePopulaireLCRParser,
            signatures=("banque populaire", "date de reglement", "total releve", "ref tire"),
        ),
        LcrNativeParserSpec(
            key="credit_agricole",
            label="Credit Agricole",
            parser_cls=CALCRParser,
            signatures=("credit agricole", "date de reglement", "nom du tireur"),
        ),
        LcrNativeParserSpec(
            key="societe_general",
            label="Societe Generale",
            parser_cls=SocieteGeneraleLCRParser,
            signatures=("societe generale", "releve de lettres de change", "total du relev"),
        ),
        LcrNativeParserSpec(
            key="lcl",
            label="LCL",
            parser_cls=LCLLCRParser,
            signatures=("lcl", "exemplaire a conserver par le tire", "total du releve"),
        ),
        LcrNativeParserSpec(
            key="ccf",
            label="CCF",
            parser_cls=CcfNativeCbParser,
            signatures=("ccf", "releve carte", "carte"),
        ),
    ]
