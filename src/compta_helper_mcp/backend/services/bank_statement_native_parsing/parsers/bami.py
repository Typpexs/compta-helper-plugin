# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Any

import pandas as pd
import pdfplumber

from compta_helper_mcp.backend.services.bank_statement_native_parsing.base import BaseParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.utils.dates_amounts import parse_date


AMOUNT_BODY_RE = r"(?:\d{1,3}(?:[ .\u202f]\d{3})*,\d{2}|\d+,\d{2})"
OP_LINE_RE = re.compile(
    rf"^\s*\d{{1,3}}\s+"
    rf"(?P<date_op>\d{{2}}\.\d{{2}})\s+"
    rf"(?P<label>.+?)\s+"
    rf"(?P<date_val>\d{{2}}\.\d{{2}})\s+"
    rf"(?P<amount>{AMOUNT_BODY_RE}[+-])\s*$"
)
YEAR_RE = re.compile(r"\b(20\d{2})\b")


class BAMIParser(BaseParser):
    bank_name = "BAMI"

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
        self._reset_native_control_totals()
        operations: list[dict[str, Any]] = []
        text_lines: list[str] = []

        with pdfplumber.open(pdf_path) as pdf:
            year_hint = self.year_hint or self._extract_year_hint(pdf) or datetime.now().year

            for page in pdf.pages:
                text = page.extract_text() or ""
                if not text:
                    continue
                text_lines.extend(text.splitlines())

                in_table = False
                for raw_line in text.splitlines():
                    line = (raw_line or "").rstrip()
                    if not line.strip():
                        continue

                    compact = self._compact(line)

                    if "LIBELLEETREFERENCE" in compact:
                        in_table = True
                        continue

                    if not in_table:
                        continue

                    if compact.startswith("ANCIENSOLDEAU"):
                        continue

                    if compact.startswith("TOTAL") or compact.startswith("NOUVEAUSOLDEAU"):
                        in_table = False
                        continue

                    m = OP_LINE_RE.match(line)
                    if not m:
                        continue

                    date_operation = parse_date(m.group("date_op"), year_hint=year_hint)
                    if date_operation is None:
                        continue

                    libelle = re.sub(r"\s+", " ", m.group("label")).strip()
                    amount, sign = self._parse_signed_amount(m.group("amount"))
                    if not libelle or amount <= 0.0:
                        continue

                    # PDF: '+' in "Credit EUR", '-' in "Debit EUR".
                    if sign == "+":
                        debit_pdf, credit_pdf = 0.0, amount
                    else:
                        debit_pdf, credit_pdf = amount, 0.0

                    operations.append(
                        {
                            "date_operation": date_operation,
                            "libelle": libelle,
                            "debit_pdf": debit_pdf,
                            "credit_pdf": credit_pdf,
                        }
                    )

        self._set_native_control_totals_from_text_lines(bank_key="bami", lines=text_lines)

        if not operations:
            return pd.DataFrame(columns=self.export_columns)

        return self.build_accounting_df(
            operations,
            date_key="date_operation",
            libelle_key="libelle",
            debit_key="debit_pdf",
            credit_key="credit_pdf",
        )

    def _extract_year_hint(self, pdf: pdfplumber.PDF) -> int | None:
        for page in pdf.pages[:2]:
            text = page.extract_text() or ""
            normalized = self._norm_text(text).upper()
            m_title = re.search(r"RELEVE\s+MENSUEL[^\n]*(20\d{2})", normalized)
            if m_title:
                return int(m_title.group(1))

            for m in YEAR_RE.finditer(text):
                year = int(m.group(1))
                if 2000 <= year <= 2100:
                    return year
        return None

    def _parse_signed_amount(self, raw: str) -> tuple[float, str]:
        txt = str(raw).strip().replace("\u20ac", "").replace("\u202f", "").replace(" ", "")
        sign = "+"
        if txt.endswith("-"):
            sign = "-"
            txt = txt[:-1]
        elif txt.endswith("+"):
            sign = "+"
            txt = txt[:-1]

        txt = txt.replace(".", "").replace(",", ".")
        try:
            return abs(float(txt)), sign
        except ValueError:
            return 0.0, sign

    def _compact(self, text: str) -> str:
        txt = self._norm_text(text).upper()
        return re.sub(r"[^A-Z0-9]", "", txt)

    def _norm_text(self, text: str) -> str:
        txt = (
            unicodedata.normalize("NFKD", text or "")
            .encode("ascii", "ignore")
            .decode("ascii")
        )
        return re.sub(r"\s+", " ", txt).strip()
