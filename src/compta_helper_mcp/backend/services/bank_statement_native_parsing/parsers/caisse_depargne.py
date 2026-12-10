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
DECIMAL_RE = re.compile(r"^\d{1,3},\d{2}$|^\d+,\d{2}$")
INTEGER_RE = re.compile(r"^\d{1,3}$")
SIGN_RE = re.compile(r"^[+\-\u2212\u2013]$")


class CaisseDEpargneParser(BaseParser):
    """Parser Caisse d'Epargne for native current-account statements."""

    def parse_pdf(self, pdf_path: str) -> pd.DataFrame:
        self._set_native_control_totals_from_pdf(bank_key="caisse_d_epargne", pdf_path=pdf_path)
        operations: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None

        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                words = page.extract_words() or []
                if not words:
                    continue

                for line in self._group_lines(words):
                    operation = self._parse_operation_line(line)
                    if operation is not None:
                        self._flush_current(current, operations)
                        current = operation
                        continue

                    detail = self._parse_deferred_card_detail(line, current=current)
                    if detail is not None and current is not None:
                        current.setdefault("counterparty_details", []).append(detail)

        self._flush_current(current, operations)

        if not operations:
            return pd.DataFrame(columns=self.export_columns)

        return self._to_accounting_df(operations)

    def _flush_current(
        self,
        current: dict[str, Any] | None,
        operations: list[dict[str, Any]],
    ) -> None:
        if current is not None:
            operations.append(current)

    def _parse_operation_line(self, words: list[dict[str, Any]]) -> dict[str, Any] | None:
        ordered = sorted(words, key=lambda w: float(w.get("x0", 0.0)))
        date_words = [
            word for word in ordered if DATE_RE.fullmatch(str(word.get("text", "")).strip())
        ]
        if len(date_words) < 2:
            return None

        amount_info = self._extract_signed_amount(ordered)
        if amount_info is None:
            return None

        sign, amount, sign_x0 = amount_info
        date_operation = parse_date(str(date_words[0].get("text", "")).strip())
        if date_operation is None:
            return None

        label = self._extract_label(
            ordered,
            start_x=float(date_words[1].get("x1", 0.0)) + 4.0,
            end_x=sign_x0 - 2.0,
        )
        if not label or self._is_ignored_label(label):
            return None

        if sign == "+":
            debit_pdf = 0.0
            credit_pdf = amount
        else:
            debit_pdf = amount
            credit_pdf = 0.0

        return {
            "date_operation": date_operation,
            "libelle": label,
            "debit_pdf": debit_pdf,
            "credit_pdf": credit_pdf,
            "counterparty_details": [],
        }

    def _parse_deferred_card_detail(
        self,
        words: list[dict[str, Any]],
        *,
        current: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        if current is None or not self._is_deferred_card_operation(str(current.get("libelle") or "")):
            return None

        ordered = sorted(words, key=lambda w: float(w.get("x0", 0.0)))
        date_words = [
            word for word in ordered if DATE_RE.fullmatch(str(word.get("text", "")).strip())
        ]
        if len(date_words) != 1:
            return None

        amount_info = self._extract_amount(ordered, min_x=300.0)
        if amount_info is None:
            return None

        amount, amount_start_x = amount_info
        if amount == 0.0:
            return None

        label = self._extract_label(
            ordered,
            start_x=float(date_words[0].get("x1", 0.0)) + 4.0,
            end_x=amount_start_x - 2.0,
        )
        if not label or self._is_ignored_label(label):
            return None

        return {"libelle": label, "amount": amount}

    def _extract_signed_amount(self, words: list[dict[str, Any]]) -> tuple[str, float, float] | None:
        amount_info = self._extract_amount(words, min_x=490.0)
        if amount_info is None:
            return None

        amount, amount_start_x = amount_info
        tokens = self._tokens(words)
        sign_candidates = [
            (abs(amount_start_x - token[1]), token[0], token[1])
            for token in tokens
            if token[1] >= 480.0 and SIGN_RE.fullmatch(token[0])
        ]
        if not sign_candidates:
            return None

        _, sign, sign_x0 = sorted(sign_candidates, key=lambda item: item[0])[0]
        if sign in {"\u2212", "\u2013"}:
            sign = "-"

        return sign, amount, sign_x0

    def _extract_amount(
        self,
        words: list[dict[str, Any]],
        *,
        min_x: float,
    ) -> tuple[float, float] | None:
        tokens = self._tokens(words)
        decimal_indices = [
            index
            for index, token in enumerate(tokens)
            if token[1] >= min_x and DECIMAL_RE.fullmatch(token[0])
        ]
        if not decimal_indices:
            return None

        decimal_index = decimal_indices[-1]
        return self._parse_amount_tokens(tokens, decimal_index, min_prefix_x=min_x - 5.0)

    def _parse_amount_tokens(
        self,
        tokens: list[tuple[str, float, float]],
        decimal_index: int,
        *,
        min_prefix_x: float,
    ) -> tuple[float, float] | None:
        parts = [tokens[decimal_index][0]]
        amount_start_x = tokens[decimal_index][1]
        cursor = decimal_index - 1

        while cursor >= 0:
            text, x0, x1 = tokens[cursor]
            next_x0 = tokens[cursor + 1][1]
            if not INTEGER_RE.fullmatch(text):
                break
            if x0 < min_prefix_x or abs(next_x0 - x1) >= 25.0:
                break
            parts.insert(0, text)
            amount_start_x = x0
            cursor -= 1

        try:
            return float("".join(parts).replace(",", ".")), amount_start_x
        except ValueError:
            return None

    def _to_accounting_df(self, operations: list[dict[str, Any]]) -> pd.DataFrame:
        rows: list[dict[str, Any]] = []
        piece = 1
        for operation in operations:
            split_rows = self._deferred_card_split_rows(operation, piece=piece)
            if split_rows is not None:
                rows.extend(split_rows)
            else:
                rows.extend(
                    self.build_accounting_rows(
                        date_value=operation["date_operation"],
                        piece=piece,
                        libelle=str(operation["libelle"]),
                        debit=float(operation.get("debit_pdf") or 0.0),
                        credit=float(operation.get("credit_pdf") or 0.0),
                    )
                )
            piece += 1

        return pd.DataFrame(rows, columns=self.export_columns)

    def _deferred_card_split_rows(
        self,
        operation: dict[str, Any],
        *,
        piece: int,
    ) -> list[dict[str, Any]] | None:
        debit_pdf = float(operation.get("debit_pdf") or 0.0)
        credit_pdf = float(operation.get("credit_pdf") or 0.0)
        label = str(operation.get("libelle") or "")
        if credit_pdf != 0.0 or debit_pdf == 0.0:
            return None
        if not self._is_deferred_card_operation(label):
            return None

        details = list(operation.get("counterparty_details") or [])
        if not details:
            return None

        date_value = operation.get("date_operation")
        rows: list[dict[str, Any]] = []
        detail_total = 0.0
        for detail in details:
            amount = float(detail.get("amount") or 0.0)
            if amount == 0.0:
                continue
            detail_total += amount
            rows.append(
                {
                    "Date": self._format_export_date(date_value),
                    "piece": piece,
                    "compte": self.counterparty_account,
                    "libelle": str(detail.get("libelle") or label),
                    "ext": "",
                    "debit": amount,
                    "credit": 0.0,
                }
            )

        residual = round(debit_pdf - detail_total, 2)
        if abs(residual) > 0.01:
            rows.append(
                {
                    "Date": self._format_export_date(date_value),
                    "piece": piece,
                    "compte": self.counterparty_account,
                    "libelle": label,
                    "ext": "",
                    "debit": residual,
                    "credit": 0.0,
                }
            )

        rows.append(
            {
                "Date": self._format_export_date(date_value),
                "piece": piece,
                "compte": self.default_gl_account,
                "libelle": label,
                "ext": "",
                "debit": 0.0,
                "credit": debit_pdf,
            }
        )
        return rows

    def _extract_label(self, words: list[dict[str, Any]], *, start_x: float, end_x: float) -> str:
        parts: list[str] = []
        for word in words:
            text = str(word.get("text", "")).strip()
            x0 = float(word.get("x0", 0.0))
            if not (start_x <= x0 < end_x):
                continue
            if not text or DATE_RE.fullmatch(text) or SIGN_RE.fullmatch(text) or DECIMAL_RE.fullmatch(text):
                continue
            parts.append(text)
        return self._clean_label(" ".join(parts))

    def _group_lines(
        self,
        words: list[dict[str, Any]],
        y_tol: float = 2.0,
    ) -> list[list[dict[str, Any]]]:
        clusters: list[list[dict[str, Any]]] = []
        for word in words:
            top = float(word.get("top", 0.0))
            for cluster in clusters:
                if abs(float(cluster[0].get("top", 0.0)) - top) <= y_tol:
                    cluster.append(word)
                    break
            else:
                clusters.append([word])

        clusters.sort(key=lambda c: float(c[0].get("top", 0.0)))
        for cluster in clusters:
            cluster.sort(key=lambda w: float(w.get("x0", 0.0)))
        return clusters

    def _tokens(self, words: list[dict[str, Any]]) -> list[tuple[str, float, float]]:
        return [
            (
                str(word.get("text", "")).strip(),
                float(word.get("x0", 0.0)),
                float(word.get("x1", 0.0)),
            )
            for word in words
        ]

    def _clean_label(self, raw: str) -> str:
        return re.sub(r"\s{2,}", " ", raw or "").strip()

    def _is_deferred_card_operation(self, label: str) -> bool:
        return "paiements differes carte" in self._normalize_label(label)

    def _is_ignored_label(self, label: str) -> bool:
        normalized = self._normalize_label(label)
        return normalized.startswith(
            (
                "date",
                "detail des operations",
                "ancien solde",
                "nouveau solde",
                "solde",
                "total",
                "page",
            )
        )

    def _normalize_label(self, label: str) -> str:
        normalized = unicodedata.normalize("NFKD", label or "")
        normalized = "".join(char for char in normalized if not unicodedata.combining(char))
        normalized = normalized.encode("ascii", "ignore").decode("ascii").lower()
        return re.sub(r"\s+", " ", normalized).strip()
