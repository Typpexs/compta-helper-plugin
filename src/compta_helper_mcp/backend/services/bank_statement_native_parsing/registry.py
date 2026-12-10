# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from dataclasses import dataclass
from typing import Type

from compta_helper_mcp.backend.services.bank_statement_native_parsing.base import BaseParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.parsers import (
    BAMIParser,
    BanquePopulaireParser,
    BanquePostaleParser,
    BNPParser,
    BoursoParser,
    CaisseDEpargneParser,
    CCFParser,
    CICParser,
    CreditAgricoleParser,
    CreditMutuelParser,
    LCLParser,
    PouyanneParser,
    QontoNativeParser,
    SocieteGeneraleParser,
)


@dataclass(frozen=True)
class NativeBankParserSpec:
    key: str
    label: str
    parser_cls: Type[BaseParser]
    signatures: tuple[str, ...]


def build_native_bank_registry() -> list[NativeBankParserSpec]:
    return [
        NativeBankParserSpec(
            key="credit_agricole",
            label="Crédit Agricole",
            parser_cls=CreditAgricoleParser,
            signatures=("credit agricole", "caisse regionale", "date d arrete"),
        ),
        NativeBankParserSpec(
            key="lcl",
            label="LCL",
            parser_cls=LCLParser,
            signatures=("lcl", "ecritures de la periode", "releve de compte"),
        ),
        NativeBankParserSpec(
            key="bourso",
            label="Bourso",
            parser_cls=BoursoParser,
            signatures=("boursobank", "boursorama", "mouvements en eur"),
        ),
        NativeBankParserSpec(
            key="bami",
            label="BAMI",
            parser_cls=BAMIParser,
            signatures=("bami", "releve mensuel", "libelle et reference"),
        ),
        NativeBankParserSpec(
            key="bnp",
            label="BNP",
            parser_cls=BNPParser,
            signatures=("bnp paribas", "bnpparibas", "date comptable"),
        ),
        NativeBankParserSpec(
            key="banque_populaire",
            label="Banque Populaire",
            parser_cls=BanquePopulaireParser,
            signatures=("banque populaire", "detail des operations de votre compte cheques", "libelle/reference"),
        ),
        NativeBankParserSpec(
            key="ccf",
            label="CCF",
            parser_cls=CCFParser,
            signatures=("ccf", "compte cheques", "date de valeur", "total des operations"),
        ),
        NativeBankParserSpec(
            key="caisse_d_epargne",
            label="Caisse d'Epargne",
            parser_cls=CaisseDEpargneParser,
            signatures=("caisse d epargne", "detail des operations compte courant", "date d operation", "montant"),
        ),
        NativeBankParserSpec(
            key="credit_mutuel",
            label="Crédit Mutuel",
            parser_cls=CreditMutuelParser,
            signatures=("credit mutuel", "total mensuel des frais"),
        ),
        NativeBankParserSpec(
            key="societe_general",
            label="Société Générale",
            parser_cls=SocieteGeneraleParser,
            signatures=("sg.fr", "releve de compte"),
        ),
        NativeBankParserSpec(
            key="qonto",
            label="Qonto",
            parser_cls=QontoNativeParser,
            signatures=("qonto", "date de valeur", "transactions"),
        ),
        NativeBankParserSpec(
            key="pouyanne",
            label="Pouyanne",
            parser_cls=PouyanneParser,
            signatures=("pouyanne",),
        ),
        NativeBankParserSpec(
            key="cic",
            label="CIC",
            parser_cls=CICParser,
            signatures=("cic", "credit industriel et commercial", "date valeur", "total des mouvements"),
        ),
        NativeBankParserSpec(
            key="banque_postal",
            label="La Banque Postale",
            parser_cls=BanquePostaleParser,
            signatures=(
                "la banque postale",
                "compte courant postal",
                "situation de vos comptes",
                "ancien solde au",
            ),
        ),
    ]
