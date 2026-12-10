# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

from compta_helper_mcp.backend.services.bank_statement_parsing.models import NormalizedOcrRow
from compta_helper_mcp.backend.services.bank_statement_parsing.reconciliation import (
    StatementControlTotalExtractor,
    StatementControlTotals,
)


class BaseParser(ABC):
    export_columns = ["Date", "piece", "compte", "libelle", "ext", "debit", "credit"]

    def __init__(
        self,
        default_gl_account: str = "512000",
        counterparty_account: str = "471000",
    ) -> None:
        self.default_gl_account = default_gl_account
        self.counterparty_account = counterparty_account
        self.native_control_totals = StatementControlTotals()

    @abstractmethod
    def parse_pdf(self, pdf_path: str) -> pd.DataFrame:
        raise NotImplementedError

    def build_accounting_rows(
        self,
        *,
        date_value: Any,
        piece: int,
        libelle: str,
        debit: float,
        credit: float,
        ext: str = "",
        extras: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        base_extras = extras or {}
        return [
            {
                "Date": self._format_export_date(date_value),
                "piece": piece,
                "compte": self.counterparty_account,
                "libelle": libelle,
                "ext": ext,
                "debit": float(debit or 0.0),
                "credit": float(credit or 0.0),
                **base_extras,
            },
            {
                "Date": self._format_export_date(date_value),
                "piece": piece,
                "compte": self.default_gl_account,
                "libelle": libelle,
                "ext": ext,
                "debit": float(credit or 0.0),
                "credit": float(debit or 0.0),
                **base_extras,
            },
        ]

    def build_accounting_df(
        self,
        operations: Iterable[dict[str, Any]],
        *,
        date_key: str = "date_operation",
        libelle_key: str = "libelle",
        debit_key: str = "debit",
        credit_key: str = "credit",
        ext_key: str | None = None,
        piece_start: int = 1,
        extra_columns: Iterable[str] | None = None,
    ) -> pd.DataFrame:
        extra_cols = list(extra_columns or [])
        rows: list[dict[str, Any]] = []
        piece = piece_start

        for op in operations:
            extras = {col: op.get(col, "") for col in extra_cols}
            rows.extend(
                self.build_accounting_rows(
                    date_value=op.get(date_key),
                    piece=piece,
                    libelle=str(op.get(libelle_key) or ""),
                    debit=float(op.get(debit_key) or 0.0),
                    credit=float(op.get(credit_key) or 0.0),
                    ext=str(op.get(ext_key) or "") if ext_key else "",
                    extras=extras,
                )
            )
            piece += 1

        return pd.DataFrame(rows, columns=[*self.export_columns, *extra_cols])

    def build_accounting_df_from_bank_df(
        self,
        df_bank: pd.DataFrame,
        *,
        date_col: str = "date_operation",
        libelle_col: str = "libelle",
        debit_col: str = "debit",
        credit_col: str = "credit",
        ext_col: str | None = None,
        piece_start: int = 1,
        extra_columns: Iterable[str] | None = None,
    ) -> pd.DataFrame:
        return self.build_accounting_df(
            df_bank.to_dict("records"),
            date_key=date_col,
            libelle_key=libelle_col,
            debit_key=debit_col,
            credit_key=credit_col,
            ext_key=ext_col,
            piece_start=piece_start,
            extra_columns=extra_columns,
        )

    def _format_export_date(self, date_value: Any) -> str:
        if date_value is None:
            return ""
        if isinstance(date_value, datetime):
            return date_value.strftime("%d/%m/%y")
        if hasattr(date_value, "strftime"):
            return date_value.strftime("%d/%m/%y")
        return str(date_value)

    def _reset_native_control_totals(self) -> None:
        self.native_control_totals = StatementControlTotals()

    def _set_native_control_totals_from_text_lines(
        self,
        *,
        bank_key: str,
        lines: Iterable[str],
    ) -> None:
        rows = [
            NormalizedOcrRow(
                page=1,
                row_index=index,
                source_kind="native_text",
                text=str(line or ""),
                cells=[str(line or "")],
            )
            for index, line in enumerate(lines)
            if str(line or "").strip()
        ]
        self.native_control_totals = StatementControlTotalExtractor().extract(bank_key=bank_key, rows=rows)

    def _set_native_control_totals_from_pdf(
        self,
        *,
        bank_key: str,
        pdf_path: str | Path,
    ) -> None:
        try:
            import pdfplumber

            lines: list[str] = []
            with pdfplumber.open(str(pdf_path)) as pdf:
                for page in pdf.pages:
                    text = page.extract_text() or ""
                    lines.extend(line for line in text.splitlines() if line.strip())
        except Exception:
            self._reset_native_control_totals()
            return

        self._set_native_control_totals_from_text_lines(bank_key=bank_key, lines=lines)
