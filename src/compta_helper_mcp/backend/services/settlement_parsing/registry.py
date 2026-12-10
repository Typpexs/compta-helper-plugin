# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from typing import Any

from .generic import GenericSettlementParser


class SettlementParserRegistry:
    def __init__(
        self,
        *,
        generic_parser: GenericSettlementParser | None = None,
        specialized: dict[str, Any] | None = None,
    ) -> None:
        self.generic_parser = generic_parser or GenericSettlementParser()
        self.specialized = dict(specialized or {})

    def resolve(self, detected_bank_key: str | None) -> Any:
        if detected_bank_key:
            parser = self.specialized.get(detected_bank_key)
            if parser is not None:
                return parser
        return self.generic_parser
