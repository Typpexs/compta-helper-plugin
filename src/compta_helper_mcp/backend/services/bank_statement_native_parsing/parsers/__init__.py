# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from compta_helper_mcp.backend.services.bank_statement_native_parsing.parsers.bami import BAMIParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.parsers.banque_postale import BanquePostaleParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.parsers.banquepopulaire import BanquePopulaireParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.parsers.bnp import BNPParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.parsers.bourso import BoursoParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.parsers.ca import CreditAgricoleParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.parsers.caisse_depargne import CaisseDEpargneParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.parsers.ccf import CCFParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.parsers.cic import CICParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.parsers.credit_mutuel import CreditMutuelParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.parsers.lcl import LCLParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.parsers.pouyanne import PouyanneParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.parsers.qonto import QontoNativeParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.parsers.societe_generale import SocieteGeneraleParser

__all__ = [
    "BAMIParser",
    "BanquePopulaireParser",
    "BanquePostaleParser",
    "BNPParser",
    "BoursoParser",
    "CaisseDEpargneParser",
    "CCFParser",
    "CICParser",
    "CreditAgricoleParser",
    "CreditMutuelParser",
    "LCLParser",
    "PouyanneParser",
    "QontoNativeParser",
    "SocieteGeneraleParser",
]
