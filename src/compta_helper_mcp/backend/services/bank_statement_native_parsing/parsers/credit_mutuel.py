# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

import re
import unicodedata
from typing import Any

import pandas as pd
import pdfplumber

from compta_helper_mcp.backend.services.bank_statement_native_parsing.base import BaseParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.utils.dates_amounts import parse_date


DATE_RE = re.compile(r"^\d{2}/\d{2}/\d{2,4}$")


class CreditMutuelParser(BaseParser):
    """
    Parser Credit Mutuel native statements.

    PDF columns are interpreted from the bank's point of view:
    - DEBIT PDF becomes a credit on the 512 bank row.
    - CREDIT PDF becomes a debit on the 512 bank row.
    """

    def parse_pdf(self, pdf_path: str) -> pd.DataFrame:
        self._set_native_control_totals_from_pdf(bank_key="credit_mutuel", pdf_path=pdf_path)
        operations: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None
        table_settings = {
            "vertical_strategy": "lines",
            "horizontal_strategy": "text",
            "intersection_tolerance": 5,
        }

        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                if self._is_fee_summary_page(page.extract_text() or ""):
                    break

                tables = page.extract_tables(table_settings=table_settings) or []
                for table in self._main_operation_tables(tables):
                    for row in table:
                        current = self._consume_table_row(row, current=current, operations=operations)

        self._flush_current(current, operations)

        if not operations:
            return pd.DataFrame(columns=self.export_columns)

        return self.build_accounting_df(
            operations,
            date_key="date_operation",
            libelle_key="libelle",
            debit_key="debit_pdf",
            credit_key="credit_pdf",
        )

    def _consume_table_row(
        self,
        row: list[str | None] | None,
        *,
        current: dict[str, Any] | None,
        operations: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        if not row or len(row) < 5:
            return current

        cells = [(cell or "").strip() for cell in row[:5]]
        date_raw = cells[0]
        date_value = parse_date(date_raw) if DATE_RE.fullmatch(date_raw) else None
        debit_pdf = self._parse_credit_mutuel_amount(cells[3])
        credit_pdf = self._parse_credit_mutuel_amount(cells[4])

        if date_value is not None and (debit_pdf is not None or credit_pdf is not None):
            self._flush_current(current, operations)
            label = self._clean_label(cells[2])
            return {
                "date_operation": date_value,
                "libelle_parts": [label] if label and not self._is_ignored_label(label) else [],
                "debit_pdf": float(debit_pdf or 0.0),
                "credit_pdf": float(credit_pdf or 0.0),
            }

        continuation = self._clean_label(cells[2])
        if current is not None and continuation and not self._is_ignored_label(continuation):
            current.setdefault("libelle_parts", []).append(continuation)

        return current

    def _main_operation_tables(self, tables: list[list[list[str | None]]]) -> list[list[list[str | None]]]:
        counts = [self._candidate_operation_count(table) for table in tables]
        if not counts or counts[0] == 0:
            return []

        selected = [tables[0]]
        for index in range(1, len(tables)):
            previous_count = counts[index - 1]
            current_count = counts[index]
            if previous_count <= 1 and current_count >= 4:
                selected.append(tables[index])
                continue
            break

        return selected

    def _candidate_operation_count(self, table: list[list[str | None]]) -> int:
        count = 0
        for row in table:
            if not row or len(row) < 5:
                continue

            cells = [(cell or "").strip() for cell in row[:5]]
            if not DATE_RE.fullmatch(cells[0]):
                continue

            if self._parse_credit_mutuel_amount(cells[3]) is not None:
                count += 1
            elif self._parse_credit_mutuel_amount(cells[4]) is not None:
                count += 1

        return count

    def _flush_current(self, current: dict[str, Any] | None, operations: list[dict[str, Any]]) -> None:
        if not current:
            return

        debit_pdf = float(current.get("debit_pdf") or 0.0)
        credit_pdf = float(current.get("credit_pdf") or 0.0)
        if debit_pdf == 0.0 and credit_pdf == 0.0:
            return

        libelle = self._clean_label(" ".join(current.get("libelle_parts", [])))
        if not libelle or self._is_ignored_label(libelle):
            return

        operations.append(
            {
                "date_operation": current.get("date_operation"),
                "libelle": libelle,
                "debit_pdf": debit_pdf,
                "credit_pdf": credit_pdf,
            }
        )

    def _parse_credit_mutuel_amount(self, raw: str | None) -> float | None:
        if not raw:
            return None

        value = str(raw).strip().replace("\u202f", " ").replace(" ", "")
        value = value.replace("\n", "")
        if not re.fullmatch(r"\d+(?:[.,]\d{2})?|\d{1,3}(?:\.\d{3})+(?:,\d{2})?", value):
            return None

        if "," in value:
            value = value.replace(".", "").replace(",", ".")

        try:
            return float(value)
        except ValueError:
            return None

    def _clean_label(self, raw: str) -> str:
        return re.sub(r"\s{2,}", " ", raw or "").strip()

    def _is_ignored_label(self, label: str) -> bool:
        compact = re.sub(r"\s+", "", label or "").upper()
        return compact.startswith(
            (
                "DATE",
                "OPERATION",
                "ANCIENSOLDE",
                "NOUVEAUSOLDE",
                "SOLDE",
                "TOTAL",
                "PAGE",
            )
        )

    def _is_fee_summary_page(self, text: str) -> bool:
        normalized = unicodedata.normalize("NFKD", text or "")
        normalized = "".join(char for char in normalized if not unicodedata.combining(char))
        normalized = re.sub(r"\s+", " ", normalized).strip().lower()
        return "total mensuel des frais" in normalized
