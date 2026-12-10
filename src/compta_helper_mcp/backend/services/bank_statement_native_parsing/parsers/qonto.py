# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from datetime import datetime
import re
from typing import Any

import pandas as pd
import pdfplumber

from compta_helper_mcp.backend.services.bank_statement_native_parsing.base import BaseParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.utils.dates_amounts import parse_date


DATE_RE = re.compile(r"^\d{2}/\d{2}$")
FULL_DATE_RE = re.compile(r"\b\d{2}/\d{2}/20\d{2}\b")
AMOUNT_RE = re.compile(
    r"^[+-]?(?:\d{1,3}(?:[ .\u202f]\d{3})+|\d+)(?:[,.]\d{2})$|^[+-]?\d+$"
)


class QontoNativeParser(BaseParser):
    """
    Parser Qonto native statements from positioned PDF words.

    Qonto native PDFs do not expose useful tables through pdfplumber, so the
    parser reads words by coordinates. PDF columns are interpreted from the
    bank's point of view:
    - DEBIT PDF becomes a credit on the 512 bank row.
    - CREDIT PDF becomes a debit on the 512 bank row.
    """

    amount_left_x = 385.0
    credit_pdf_column_x = 470.0

    def parse_pdf(self, pdf_path: str) -> pd.DataFrame:
        self._set_native_control_totals_from_pdf(bank_key="qonto", pdf_path=pdf_path)
        operations: list[dict[str, Any]] = []
        last_date: datetime | None = None

        with pdfplumber.open(pdf_path) as pdf:
            period_start, period_end = self._extract_period(pdf)
            year_hint = self._default_year_hint(period_start, period_end)

            for page_index, page in enumerate(pdf.pages, start=1):
                words = page.extract_words(x_tolerance=1, y_tolerance=3, keep_blank_chars=False) or []
                for line in self._group_words_by_line(words):
                    operation = self._parse_line(
                        line,
                        page_index=page_index,
                        last_date=last_date,
                        year_hint=year_hint,
                        period_start=period_start,
                        period_end=period_end,
                    )
                    if operation is None:
                        continue

                    last_date = operation["date_operation"]
                    operations.append(operation)

        if not operations:
            return pd.DataFrame(columns=self.export_columns)

        return self.build_accounting_df(
            operations,
            date_key="date_operation",
            libelle_key="libelle",
            debit_key="debit_pdf",
            credit_key="credit_pdf",
        )

    def _parse_line(
        self,
        line: list[dict[str, Any]],
        *,
        page_index: int,
        last_date: datetime | None,
        year_hint: int | None,
        period_start: datetime | None,
        period_end: datetime | None,
    ) -> dict[str, Any] | None:
        if not line:
            return None

        top = float(line[0].get("top") or 0.0)
        if self._is_outside_operation_area(page_index=page_index, top=top):
            return None

        amounts = [
            word
            for word in line
            if self._looks_like_amount(str(word.get("text") or ""))
            and float(word.get("x0") or 0.0) >= self.amount_left_x
        ]
        if not amounts:
            return None

        amount_word = max(amounts, key=lambda word: float(word.get("x0") or 0.0))
        amount = self._parse_amount(str(amount_word.get("text") or ""))
        if amount is None:
            return None

        date_word = self._find_operation_date_word(line)
        date_operation = (
            self._parse_qonto_date(
                str(date_word.get("text") or ""),
                year_hint=year_hint,
                period_start=period_start,
                period_end=period_end,
            )
            if date_word is not None
            else last_date
        )
        if date_operation is None:
            return None

        label = self._extract_label(line, amount_word=amount_word, date_word=date_word)
        if not label or self._is_ignored_label(label):
            return None

        debit_pdf = amount if float(amount_word.get("x0") or 0.0) < self.credit_pdf_column_x else 0.0
        credit_pdf = amount if float(amount_word.get("x0") or 0.0) >= self.credit_pdf_column_x else 0.0
        if debit_pdf == 0.0 and credit_pdf == 0.0:
            return None

        return {
            "date_operation": date_operation,
            "libelle": label,
            "debit_pdf": debit_pdf,
            "credit_pdf": credit_pdf,
        }

    def _group_words_by_line(self, words: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        lines: list[list[dict[str, Any]]] = []
        line_tops: list[float] = []

        for word in sorted(words, key=lambda item: (float(item.get("top") or 0.0), float(item.get("x0") or 0.0))):
            top = float(word.get("top") or 0.0)
            for index, line_top in enumerate(line_tops):
                if abs(line_top - top) <= 2.5:
                    lines[index].append(word)
                    break
            else:
                line_tops.append(top)
                lines.append([word])

        return [sorted(line, key=lambda item: float(item.get("x0") or 0.0)) for line in lines]

    def _extract_period(self, pdf: pdfplumber.PDF) -> tuple[datetime | None, datetime | None]:
        full_dates: list[datetime] = []
        for page in pdf.pages[:1]:
            text = page.extract_text() or ""
            for raw in FULL_DATE_RE.findall(text):
                parsed = parse_date(raw)
                if parsed is not None:
                    full_dates.append(parsed)

        if len(full_dates) >= 2:
            return min(full_dates), max(full_dates)
        if full_dates:
            return full_dates[0], full_dates[0]
        return None, None

    def _default_year_hint(self, period_start: datetime | None, period_end: datetime | None) -> int | None:
        if period_start is not None:
            return period_start.year
        if period_end is not None:
            return period_end.year
        return None

    def _parse_qonto_date(
        self,
        raw: str,
        *,
        year_hint: int | None,
        period_start: datetime | None,
        period_end: datetime | None,
    ) -> datetime | None:
        if not raw:
            return None

        years: list[int] = []
        if period_start is not None:
            years.append(period_start.year)
        if period_end is not None and period_end.year not in years:
            years.append(period_end.year)
        if year_hint is not None and year_hint not in years:
            years.append(year_hint)

        for year in years or [None]:
            parsed = parse_date(raw, year_hint=year)
            if parsed is None:
                continue
            if period_start is None or period_end is None:
                return parsed
            if period_start.date() <= parsed.date() <= period_end.date():
                return parsed

        return parse_date(raw, year_hint=year_hint)

    def _find_operation_date_word(self, line: list[dict[str, Any]]) -> dict[str, Any] | None:
        for word in line:
            text = str(word.get("text") or "")
            if DATE_RE.fullmatch(text) and float(word.get("x0") or 0.0) <= 90.0:
                return word
        return None

    def _extract_label(
        self,
        line: list[dict[str, Any]],
        *,
        amount_word: dict[str, Any],
        date_word: dict[str, Any] | None,
    ) -> str:
        amount_x = float(amount_word.get("x0") or 0.0)
        date_x1 = float(date_word.get("x1") or 85.0) if date_word is not None else 85.0
        parts: list[str] = []

        for word in line:
            text = str(word.get("text") or "").strip()
            x0 = float(word.get("x0") or 0.0)
            if not text:
                continue
            if x0 <= date_x1 + 2:
                continue
            if x0 >= amount_x - 4:
                continue
            if text in {"+", "-", "EUR"}:
                continue
            parts.append(text)

        return self._clean_label(" ".join(parts))

    def _is_outside_operation_area(self, *, page_index: int, top: float) -> bool:
        if page_index == 1 and top < 240.0:
            return True
        return top > 725.0

    def _looks_like_amount(self, raw: str) -> bool:
        return bool(AMOUNT_RE.fullmatch((raw or "").strip()))

    def _parse_amount(self, raw: str | None) -> float | None:
        if not raw:
            return None

        value = str(raw).strip().replace("\u202f", " ").replace(" ", "")
        value = value.replace("\u20ac", "")
        if "," in value:
            value = value.replace(".", "").replace(",", ".")

        try:
            return abs(float(value))
        except ValueError:
            return None

    def _clean_label(self, raw: str) -> str:
        return re.sub(r"\s{2,}", " ", raw or "").strip()

    def _is_ignored_label(self, label: str) -> bool:
        normalized = re.sub(r"\s+", " ", label or "").strip().lower()
        compact = re.sub(r"[^a-z0-9]+", "", normalized)
        if not compact:
            return True
        if compact.startswith(
            (
                "qontounemarquede",
                "qontosaaucapital",
                "olindasa",
                "datedevaleur",
                "transactions",
                "total",
                "solde",
                "iban",
                "bic",
            )
        ):
            return True
        if any(fragment in normalized for fragment in ("siege social", "rcs paris", " au capital")):
            return True
        return " usd " in f" {normalized} " and "=" in normalized
