# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from abc import ABC, abstractmethod

from .models import SettlementParseOutcome, SettlementRow


class BaseSettlementParser(ABC):
    parser_key = "generic_ocr_lcr_parser"
    parser_version = "2.0"

    @abstractmethod
    def parse(self, rows: list[SettlementRow]) -> SettlementParseOutcome:
        raise NotImplementedError
