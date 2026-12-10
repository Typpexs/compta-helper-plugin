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


STATEMENT_DATE_RE = re.compile(r"\bAU\s+(\d{2}/\d{2}/\d{4})\b", re.IGNORECASE)
OP_LINE_RE = re.compile(
    r"^\s*(?P<date_comp>\d{2}/\d{2})\s+"
    r"(?P<label>.*?)\s+"
    r"(?P<ref>[A-Z0-9]{4,})\s+"
    r"(?P<date_op>\d{2}/\d{2})\s+"
    r"(?P<date_val>\d{2}/\d{2})\s+"
    r"(?P<amount>[+-]?\s*[0-9 ]+,[0-9]{2})\s*(?:\S.*)?$"
)


class BanquePopulaireParser(BaseParser):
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
        year_hint = self.year_hint
        in_main_table = False

        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                text = page.extract_text(layout=True) or page.extract_text() or ""
                if not text:
                    continue
                text_lines.extend(text.splitlines())

                if year_hint is None:
                    year_hint = self._extract_year_hint(text)
                if year_hint is None:
                    year_hint = datetime.now().year

                for raw_line in text.splitlines():
                    line = (raw_line or "").strip()
                    if not line:
                        continue

                    compact = self._compact(line)

                    if "DETAILDESOPERATIONSDEVOTRECOMPTECHEQUES" in compact:
                        in_main_table = True
                        continue

                    if not in_main_table:
                        continue

                    if compact.startswith("TOTALDESMOUVEMENTS"):
                        in_main_table = False
                        continue

                    if (
                        compact.startswith("DATECOMPTA")
                        or compact.startswith("DATEOPERATION")
                        or "LIBELLE/REFERENCE" in compact
                        or compact == "MONTANT"
                    ):
                        continue

                    m = OP_LINE_RE.match(line)
                    if not m:
                        continue

                    date_operation = self._parse_bp_date(m.group("date_comp"), year_hint)
                    if date_operation is None:
                        continue

                    label = self._clean_label(m.group("label"))
                    amount_signed = self._parse_signed_amount(m.group("amount"))
                    if not label:
                        continue

                    # Rule requested by user:
                    # positive MONTANT => debit banque => credit_pdf
                    # negative MONTANT => credit banque => debit_pdf
                    if amount_signed >= 0:
                        debit_pdf = 0.0
                        credit_pdf = float(amount_signed)
                    else:
                        debit_pdf = float(abs(amount_signed))
                        credit_pdf = 0.0

                    operations.append(
                        {
                            "date_operation": date_operation,
                            "libelle": label,
                            "debit_pdf": debit_pdf,
                            "credit_pdf": credit_pdf,
                        }
                    )

        self._set_native_control_totals_from_text_lines(bank_key="banque_populaire", lines=text_lines)

        if not operations:
            return pd.DataFrame(columns=self.export_columns)

        return self.build_accounting_df(
            operations,
            date_key="date_operation",
            libelle_key="libelle",
            debit_key="debit_pdf",
            credit_key="credit_pdf",
        )

    def _extract_year_hint(self, text: str) -> int | None:
        normalized = self._norm_text(text).upper()
        m = STATEMENT_DATE_RE.search(normalized)
        if not m:
            return None
        try:
            return datetime.strptime(m.group(1), "%d/%m/%Y").year
        except ValueError:
            return None

    def _parse_bp_date(self, raw_ddmm: str, year_hint: int) -> datetime | None:
        raw = str(raw_ddmm or "").strip().replace("/", ".")
        return parse_date(raw, year_hint=year_hint)

    def _parse_signed_amount(self, raw: str) -> float:
        txt = re.sub(r"[^\d,\-+ ]", "", str(raw or ""))
        txt = txt.replace(" ", "")
        sign = -1.0 if txt.startswith("-") else 1.0
        txt = txt.lstrip("+-")
        txt = txt.replace(",", ".")
        try:
            return sign * float(txt)
        except ValueError:
            return 0.0

    def _clean_label(self, value: str) -> str:
        return re.sub(r"\s+", " ", str(value or "")).strip()

    def _compact(self, value: str) -> str:
        txt = unicodedata.normalize("NFKD", str(value or ""))
        txt = "".join(ch for ch in txt if not unicodedata.combining(ch))
        return re.sub(r"\s+", "", txt).upper()

    def _norm_text(self, value: str) -> str:
        txt = unicodedata.normalize("NFKD", str(value or ""))
        txt = "".join(ch for ch in txt if not unicodedata.combining(ch))
        return re.sub(r"\s+", " ", txt).strip()
