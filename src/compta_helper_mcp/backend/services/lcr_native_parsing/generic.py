# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from pathlib import Path
from uuid import UUID

from compta_helper_mcp.backend.services.lcr_native_parsing.accounting import LcrAccountingConfig
from compta_helper_mcp.backend.services.lcr_parsing.models import ParsedLcrDocument
from compta_helper_mcp.backend.services.lcr_parsing.settlement_adapter import build_parsed_lcr_from_settlement
from compta_helper_mcp.backend.services.settlement_parsing import (
    GenericSettlementParser,
    SettlementInputNormalizer,
)


class GenericNativeLcrParser:
    parser_key = "generic_native_lcr_parser"
    parser_version = "2.0"
    detected_bank_key = "generic"

    def __init__(
        self,
        *,
        normalizer: SettlementInputNormalizer | None = None,
        parser: GenericSettlementParser | None = None,
        accounting_config: LcrAccountingConfig | None = None,
    ) -> None:
        self.normalizer = normalizer or SettlementInputNormalizer()
        self.parser = parser or GenericSettlementParser()
        self.accounting_config = accounting_config or LcrAccountingConfig()

    def parse_pdf(self, *, document_id: UUID, pdf_path: Path) -> ParsedLcrDocument:
        rows = self.normalizer.normalize_pdf_path(pdf_path)
        outcome = self.parser.parse(rows)
        return build_parsed_lcr_from_settlement(
            document_id=document_id,
            outcome=outcome,
            parser_key=self.parser_key,
            parser_version=self.parser_version,
            detected_bank_key=self.detected_bank_key,
            accounting_config=self.accounting_config,
        )
