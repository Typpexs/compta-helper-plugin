# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

import re
from typing import Any

import pandas as pd
import pdfplumber

from compta_helper_mcp.backend.services.bank_statement_native_parsing.base import BaseParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.utils.dates_amounts import parse_amount, parse_date


class CCFParser(BaseParser):
    """
    Parser CCF compte cheques.

    The native CCF PDF table maps PDF debit/credit columns from the bank's
    perspective. `BaseParser` then mirrors those amounts onto the 512 bank row.
    """

    def __init__(
        self,
        default_gl_account: str = "512000",
        counterparty_account: str = "471000",
        year_hint: int | None = None,
    ) -> None:
        super().__init__(
            default_gl_account=default_gl_account,
            counterparty_account=counterparty_account,
        )
        self.year_hint = year_hint

    def parse_pdf(self, pdf_path: str) -> pd.DataFrame:
        self._set_native_control_totals_from_pdf(bank_key="ccf", pdf_path=pdf_path)
        rows: list[dict[str, Any]] = []
        table_settings = {
            "vertical_strategy": "lines",
            "horizontal_strategy": "text",
            "intersection_tolerance": 5,
        }

        with pdfplumber.open(pdf_path) as pdf:
            self.year_hint = self.year_hint or self._extract_year_hint(pdf)
            for page in pdf.pages:
                tables = page.extract_tables(table_settings=table_settings) or []
                for table in tables:
                    for row in table:
                        operation = self._parse_table_row(row)
                        if operation is not None:
                            rows.append(operation)

        if not rows:
            return pd.DataFrame(columns=self.export_columns)

        df_bank = pd.DataFrame(rows)
        df_bank = df_bank[(df_bank["debit"] != 0.0) | (df_bank["credit"] != 0.0)]
        return self._to_accounting(df_bank)

    def _extract_year_hint(self, pdf: pdfplumber.PDF) -> int | None:
        years: list[int] = []
        for page in pdf.pages[:2]:
            text = page.extract_text() or ""
            years.extend(int(match) for match in re.findall(r"\b20\d{2}\b", text))
        if not years:
            return None
        return max(set(years), key=years.count)

    def _parse_table_row(self, row: list[str | None] | None) -> dict[str, Any] | None:
        if not row or len(row) < 5:
            return None

        embedded_operation = self._parse_embedded_operation(row)
        if embedded_operation is not None:
            return embedded_operation

        date_raw = (row[0] or "").strip()
        prefix_lib = ""

        if re.fullmatch(r"\d{2}/\d{2}", date_raw):
            op_date = date_raw
        else:
            match = re.match(r"(\d{2}/\d{2})\s+(.*)", date_raw)
            if not match:
                return None
            op_date = match.group(1)
            prefix_lib = re.sub(r"\d{2}/\d{2}/\d{4}", "", match.group(2)).strip()

        libelle_col = (row[4] or "").strip()
        libelle = self._clean_label(f"{prefix_lib} {libelle_col}".strip() if prefix_lib else libelle_col)
        if self._is_ignored_label(libelle):
            return None

        debit_raw = ""
        credit_raw = ""
        if prefix_lib:
            if len(row) > 6 and row[6]:
                debit_raw = row[6].strip()
            if len(row) > 1 and row[-2]:
                credit_raw = row[-2].strip()
        else:
            if len(row) > 7 and row[7]:
                debit_raw = row[7].strip()
            if row[-1]:
                credit_raw = row[-1].strip()

        debit = self._parse_amount_or_zero(debit_raw)
        credit = self._parse_amount_or_zero(credit_raw)
        if debit == 0.0 and credit == 0.0:
            return None

        return {
            "date_operation": self._parse_ccf_date(op_date),
            "libelle": libelle,
            "debit": debit,
            "credit": credit,
        }

    def _parse_embedded_operation(self, row: list[str | None]) -> dict[str, Any] | None:
        cells = [(cell or "").strip() for cell in row]
        nonempty_cells = [cell for cell in cells if cell]
        if len(nonempty_cells) != 1:
            return None

        raw = nonempty_cells[0]
        if "," not in raw:
            return None

        date_match = re.search(r"\d{2}/\d{2}", raw)
        amount_match = None
        amount_pattern = r"(?<!\d)(?:\d{1,3}(?:[\s\u202f]\d{3})+|\d+),\d{2}(?!\d)"
        for match in re.finditer(amount_pattern, raw):
            amount_match = match

        if date_match is None or amount_match is None:
            return None

        amount = self._parse_amount_or_zero(amount_match.group(0))
        if amount == 0.0:
            return None

        label_start = date_match.end()
        label_end = amount_match.start()
        libelle = self._clean_label(raw[label_start:label_end])
        if self._is_ignored_label(libelle):
            return None

        # When pdfplumber merges the whole CCF row into one cell, the amount
        # belongs to the rightmost amount column in the source table.
        return {
            "date_operation": self._parse_ccf_date(date_match.group(0)),
            "libelle": libelle,
            "debit": 0.0,
            "credit": amount,
        }

    def _parse_ccf_date(self, raw: str):
        if not raw:
            return None
        return parse_date(raw.strip(), year_hint=self.year_hint)

    def _parse_amount_or_zero(self, raw: str) -> float:
        amount = parse_amount(raw) if raw else None
        return float(amount or 0.0)

    def _clean_label(self, raw: str) -> str:
        return re.sub(r"\s{2,}", " ", raw or "").strip()

    def _is_ignored_label(self, label: str) -> bool:
        compact = re.sub(r"\s+", "", label or "").upper()
        return compact.startswith(
            (
                "ANCIENSOLDE",
                "TOTALDESOPERATIONS",
                "NOUVEAUSOLDE",
                "DATE",
            )
        )

    def _to_accounting(self, df_bank: pd.DataFrame) -> pd.DataFrame:
        if df_bank is None or df_bank.empty:
            return pd.DataFrame(columns=self.export_columns)
        return self.build_accounting_df_from_bank_df(
            df_bank,
            date_col="date_operation",
            libelle_col="libelle",
            debit_col="debit",
            credit_col="credit",
        )
