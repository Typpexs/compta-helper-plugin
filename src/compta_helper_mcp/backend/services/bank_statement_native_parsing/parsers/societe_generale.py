# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

import re
from typing import Any

import pandas as pd
import pdfplumber

from compta_helper_mcp.backend.services.bank_statement_native_parsing.base import BaseParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.utils.dates_amounts import parse_date


DATE_RE = re.compile(r"^\d{2}/\d{2}/\d{2,4}$")


class SocieteGeneraleParser(BaseParser):
    """
    Parser Societe Generale native statements.

    PDF columns are interpreted from the bank's point of view:
    - DEBIT PDF becomes a credit on the 512 bank row.
    - CREDIT PDF becomes a debit on the 512 bank row.
    """

    def parse_pdf(self, pdf_path: str) -> pd.DataFrame:
        self._set_native_control_totals_from_pdf(bank_key="societe_general", pdf_path=pdf_path)
        operations: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None
        table_settings = {
            "vertical_strategy": "lines",
            "horizontal_strategy": "text",
            "intersection_tolerance": 5,
        }

        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                for table in page.extract_tables(table_settings=table_settings) or []:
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

        cells = [(cell or "").strip() for cell in row]
        date_raw = cells[0]
        date_value = parse_date(date_raw) if DATE_RE.fullmatch(date_raw) else None
        debit_pdf = self._parse_societe_generale_amount(cells[-2])
        credit_pdf = self._parse_societe_generale_amount(cells[-1])

        if date_value is not None and (debit_pdf is not None or credit_pdf is not None):
            self._flush_current(current, operations)
            label = self._extract_label(cells)
            return {
                "date_operation": date_value,
                "libelle_parts": [label] if label and not self._is_ignored_label(label) else [],
                "debit_pdf": float(debit_pdf or 0.0),
                "credit_pdf": float(credit_pdf or 0.0),
            }

        continuation = self._extract_label(cells)
        if current is not None and continuation and not self._is_ignored_label(continuation):
            current.setdefault("libelle_parts", []).append(continuation)

        return current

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

    def _parse_societe_generale_amount(self, raw: str | None) -> float | None:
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
        label = re.sub(r"\s{2,}", " ", raw or "").strip()
        label = re.sub(
            r"\b(carte)\s*x?(\d{4})(\d{2})[ /]*(\d{2})",
            r"\1 x\2 \3/\4 ",
            label,
            flags=re.IGNORECASE,
        )
        label = re.sub(r"\b(vir)\s*instal\s*re", r"\1 instal re ", label, flags=re.IGNORECASE)
        label = re.sub(r"\b(vir)\s*inst\s*re", r"\1 inst re ", label, flags=re.IGNORECASE)
        label = re.sub(r"vireuropeenemis", " vir europeen emis ", label, flags=re.IGNORECASE)
        label = re.sub(r"([A-Za-z])(\d{4,})\b", r"\1 \2", label)
        label = re.sub(r"\s{2,}", " ", label)
        return label.strip()

    def _extract_label(self, cells: list[str]) -> str:
        if len(cells) <= 4:
            return ""

        parts = []
        for cell in cells[2:-2]:
            text = self._clean_label(cell)
            if text and not DATE_RE.fullmatch(text):
                parts.append(text)
        return self._clean_label(" ".join(parts))

    def _is_ignored_label(self, label: str) -> bool:
        compact = re.sub(r"\s+", "", label or "").upper()
        return compact.startswith(
            (
                "DATE",
                "NATUREDEL'OPERATION",
                "NATUREDELOPERATION",
                "ANCIENSOLDE",
                "NOUVEAUSOLDE",
                "SOLDE",
                "TOTAL",
                "PAGE",
            )
        )
