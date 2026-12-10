# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

import re
import statistics
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

import pandas as pd
import pdfplumber

from compta_helper_mcp.backend.services.bank_statement_native_parsing.base import BaseParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.utils.dates_amounts import parse_amount, parse_date
from compta_helper_mcp.backend.services.bank_statement_parsing.reconciliation import StatementControlTotals


DATE_TOKEN_RE = re.compile(r"^\d{2}\.\d{2}$")
AMOUNT_TOKEN_RE = re.compile(r"^(?:\d{1,3}(?:[ \u202f]\d{3})*,\d{2}|\d+,\d{2})$")
STATEMENT_YEAR_RE = re.compile(r"DATE D[' ]ARRETE\s*:\s*\d{1,2}\s+\w+\s+(\d{4})", re.IGNORECASE)

SKIP_PREFIXES = (
    "ancien solde",
    "date ope",
    "date valeur",
    "libelle des operations",
    "debit",
    "credit",
)
TABLE_END_PREFIXES = (
    "total des operations",
    "nouveau solde",
    "les sommes figurant",
    "caisse regionale",
    "compte courant n",
)


@dataclass
class _Columns:
    date_op_x0: float
    date_val_x0: float
    libelle_x0: float
    debit_x0: float
    credit_x0: float
    header_top: float


class CreditAgricoleParser(BaseParser):
    bank_name = "Credit Agricole"

    def parse_pdf(self, pdf_path: str) -> pd.DataFrame:
        self._set_native_control_totals_from_pdf(bank_key="credit_agricole", pdf_path=pdf_path)
        operations: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None
        year_hint: int | None = None
        last_cols: _Columns | None = None
        control_debit_total = Decimal("0.00")
        control_credit_total = Decimal("0.00")
        control_total_rows = 0

        with pdfplumber.open(pdf_path) as pdf:
            for page_index, page in enumerate(pdf.pages, start=1):
                page_text = page.extract_text() or ""
                page_year = self._extract_year_hint(page_text)
                if page_year is not None:
                    year_hint = page_year
                if year_hint is None:
                    year_hint = datetime.now().year

                words = page.extract_words() or []
                if not words:
                    continue

                cols = self._find_columns(words)
                if cols is None:
                    if last_cols is None:
                        continue
                    cols = _Columns(
                        date_op_x0=last_cols.date_op_x0,
                        date_val_x0=last_cols.date_val_x0,
                        libelle_x0=last_cols.libelle_x0,
                        debit_x0=last_cols.debit_x0,
                        credit_x0=last_cols.credit_x0,
                        header_top=0.0,
                    )
                else:
                    last_cols = cols

                for line_words in self._group_lines(words):
                    line_top = float(line_words[0].get("top", 0.0))
                    if line_top <= cols.header_top + 2.0:
                        continue

                    line_text = " ".join(str(w.get("text", "")).strip() for w in line_words).strip()
                    if not line_text:
                        continue

                    if self._is_total_operations_line(line_text):
                        debit_total = self._extract_amount_range(line_words, cols.debit_x0, cols.credit_x0)
                        credit_total = self._extract_amount_range(line_words, cols.credit_x0, float("inf"))
                        if debit_total is not None or credit_total is not None:
                            control_debit_total += Decimal(str(debit_total or 0.0)).quantize(Decimal("0.01"))
                            control_credit_total += Decimal(str(credit_total or 0.0)).quantize(Decimal("0.01"))
                            control_total_rows += 1

                    if self._is_table_terminator(line_text):
                        self._flush_current(current, operations)
                        current = None
                        break

                    start_dates = self._extract_start_dates(line_words, cols.debit_x0)
                    libelle = self._extract_text_range(line_words, cols.libelle_x0, cols.debit_x0)
                    debit_col = self._extract_amount_range(line_words, cols.debit_x0, cols.credit_x0)
                    credit_col = self._extract_amount_range(line_words, cols.credit_x0, float("inf"))
                    # Reading an amount from anywhere on the line rescues an
                    # operation whose amount missed its column, but only a line
                    # that opens an operation can be read that way: a wording
                    # line prints figures of its own -- a foreign currency
                    # amount, an exchange rate -- and none of them is what the
                    # account was moved by.
                    if debit_col is None and credit_col is None and start_dates:
                        fallback = self._extract_amount_with_side_anywhere(
                            line_words,
                            cols.debit_x0,
                            cols.credit_x0,
                        )
                        if fallback is not None:
                            side, amount = fallback
                            if side == "debit":
                                debit_col = amount
                            else:
                                credit_col = amount

                    is_new_operation = len(start_dates) >= 2
                    if not is_new_operation and len(start_dates) == 1 and (libelle or debit_col is not None or credit_col is not None):
                        is_new_operation = True

                    if is_new_operation:
                        self._flush_current(current, operations)
                        current = self._start_operation(
                            op_date=start_dates[0],
                            year_hint=year_hint,
                            libelle=libelle,
                            debit_col=debit_col,
                            credit_col=credit_col,
                            source_page=page_index,
                        )
                        continue

                    if current is None:
                        continue

                    if libelle and not self._is_skippable_label(libelle):
                        current["libelle_parts"].append(libelle)

                    # Le sens PDF est conserve ici; l'inversion banque est geree dans BaseParser.
                    # A following line completes an operation that is still
                    # missing its amount; it never corrects one already read.
                    if debit_col is not None and debit_col != 0.0 and not current["debit_pdf"]:
                        current["debit_pdf"] = float(debit_col)
                    if credit_col is not None and credit_col != 0.0 and not current["credit_pdf"]:
                        current["credit_pdf"] = float(credit_col)

            self._flush_current(current, operations)

        if control_total_rows:
            self.native_control_totals = StatementControlTotals(
                debit_total=control_debit_total.quantize(Decimal("0.01")),
                credit_total=control_credit_total.quantize(Decimal("0.01")),
                source="credit_agricole_column_totals",
                validation_required=True,
            )

        if not operations:
            return pd.DataFrame(columns=self.export_columns)

        return self.build_accounting_df(
            operations,
            date_key="date_operation",
            libelle_key="libelle",
            debit_key="debit_pdf",
            credit_key="credit_pdf",
            extra_columns=["source_page"],
        )

    def _start_operation(
        self,
        *,
        op_date: str,
        year_hint: int,
        libelle: str,
        debit_col: float | None,
        credit_col: float | None,
        source_page: int,
    ) -> dict[str, Any] | None:
        date_operation = parse_date(op_date, year_hint=year_hint)
        if date_operation is None:
            return None

        op: dict[str, Any] = {
            "date_operation": date_operation,
            "libelle_parts": [],
            # Le sens PDF est conserve ici; l'inversion banque est geree dans BaseParser.
            "debit_pdf": float(debit_col or 0.0),
            "credit_pdf": float(credit_col or 0.0),
            "source_page": source_page,
        }
        if libelle and not self._is_skippable_label(libelle):
            op["libelle_parts"].append(libelle)
        return op

    def _flush_current(
        self,
        current: dict[str, Any] | None,
        out: list[dict[str, Any]],
    ) -> None:
        if not current:
            return

        libelle = " ".join(str(x).strip() for x in current.get("libelle_parts", []) if x).strip()
        if not libelle or self._is_skippable_label(libelle):
            return

        debit_pdf = float(current.get("debit_pdf") or 0.0)
        credit_pdf = float(current.get("credit_pdf") or 0.0)
        if debit_pdf == 0.0 and credit_pdf == 0.0:
            return

        out.append(
            {
                "date_operation": current.get("date_operation"),
                "libelle": libelle,
                "debit_pdf": debit_pdf,
                "credit_pdf": credit_pdf,
                "source_page": int(current.get("source_page") or 1),
            }
        )

    def _extract_year_hint(self, text: str) -> int | None:
        normalized = self._norm_text(text).upper()
        m = STATEMENT_YEAR_RE.search(normalized)
        if not m:
            return None
        return int(m.group(1))

    def _find_columns(self, words: list[dict[str, Any]]) -> _Columns | None:
        lines = self._group_lines(words, y_tol=2.4)
        header_line: list[dict[str, Any]] | None = None

        for line in lines:
            normalized = {self._norm_token(str(w.get("text", ""))) for w in line}
            if "DEBIT" in normalized and "CREDIT" in normalized:
                header_line = line
                break

        if header_line is None:
            return None

        header_top = float(header_line[0].get("top", 0.0))
        debit_word = self._find_word(words, "DEBIT", near_top=header_top)
        credit_word = self._find_word(words, "CREDIT", near_top=header_top)
        if debit_word is None or credit_word is None:
            return None

        debit_x0 = float(debit_word.get("x0", 0.0))
        credit_x0 = float(credit_word.get("x0", 0.0))
        if credit_x0 < debit_x0:
            debit_x0, credit_x0 = credit_x0, debit_x0

        libelle_word = self._find_word(words, "LIBELLE", near_top=header_top)
        libelle_x0 = float(libelle_word.get("x0", 0.0)) if libelle_word else 0.0

        date_pair = self._infer_date_columns(lines, debit_x0, header_top)
        if date_pair is None:
            return None
        date_op_x0, date_val_x0 = date_pair

        if libelle_x0 <= date_val_x0:
            libelle_x0 = date_val_x0 + 45.0

        if not (date_op_x0 < date_val_x0 < debit_x0):
            return None

        return _Columns(
            date_op_x0=date_op_x0,
            date_val_x0=date_val_x0,
            libelle_x0=libelle_x0,
            debit_x0=debit_x0,
            credit_x0=credit_x0,
            header_top=header_top,
        )

    def _infer_date_columns(
        self,
        lines: list[list[dict[str, Any]]],
        debit_x0: float,
        header_top: float,
    ) -> tuple[float, float] | None:
        pairs: list[tuple[float, float]] = []

        for line in lines:
            top = float(line[0].get("top", 0.0))
            if top <= header_top + 2.0:
                continue
            dates = [w for w in line if DATE_TOKEN_RE.fullmatch(str(w.get("text", "")).strip())]
            dates = [w for w in dates if float(w.get("x0", 0.0)) < debit_x0]
            if len(dates) < 2:
                continue
            dates.sort(key=lambda w: float(w.get("x0", 0.0)))
            pairs.append((float(dates[0]["x0"]), float(dates[1]["x0"])))

        if pairs:
            return (
                float(statistics.median([x[0] for x in pairs])),
                float(statistics.median([x[1] for x in pairs])),
            )

        return None

    def _find_word(
        self,
        words: list[dict[str, Any]],
        token: str,
        *,
        near_top: float,
    ) -> dict[str, Any] | None:
        matches = [
            w
            for w in words
            if self._norm_token(str(w.get("text", ""))) == token
            and abs(float(w.get("top", 0.0)) - near_top) <= 45.0
        ]
        if not matches:
            return None
        return sorted(matches, key=lambda w: float(w.get("x0", 0.0)))[0]

    def _group_lines(
        self,
        words: list[dict[str, Any]],
        y_tol: float = 1.7,
    ) -> list[list[dict[str, Any]]]:
        clusters: list[list[dict[str, Any]]] = []
        for word in words:
            top = float(word.get("top", 0.0))
            placed = False
            for cluster in clusters:
                if abs(float(cluster[0].get("top", 0.0)) - top) <= y_tol:
                    cluster.append(word)
                    placed = True
                    break
            if not placed:
                clusters.append([word])

        clusters.sort(key=lambda c: float(c[0].get("top", 0.0)))
        for cluster in clusters:
            cluster.sort(key=lambda w: float(w.get("x0", 0.0)))
        return clusters

    def _extract_start_dates(
        self,
        words: list[dict[str, Any]],
        debit_x0: float,
    ) -> list[str]:
        dates: list[tuple[float, str]] = []
        for word in words:
            text = str(word.get("text", "")).strip()
            if not DATE_TOKEN_RE.fullmatch(text):
                continue
            x0 = float(word.get("x0", 0.0))
            if x0 >= debit_x0:
                continue
            dates.append((x0, text))

        if len(dates) < 2:
            return []

        dates.sort(key=lambda x: x[0])
        return [dates[0][1], dates[1][1]]

    def _extract_text_range(
        self,
        words: list[dict[str, Any]],
        x0: float,
        x1: float,
    ) -> str:
        parts: list[str] = []
        for word in words:
            wx0 = float(word.get("x0", 0.0))
            text = str(word.get("text", "")).strip()
            if not (x0 <= wx0 < x1):
                continue
            if not text:
                continue
            if DATE_TOKEN_RE.fullmatch(text):
                continue
            if AMOUNT_TOKEN_RE.fullmatch(text):
                continue
            if not self._norm_token(text):
                continue
            parts.append(text)
        return " ".join(parts).strip()

    def _extract_amount_range(
        self,
        words: list[dict[str, Any]],
        x0: float,
        x1: float,
    ) -> float | None:
        left_margin = 24.0
        right_margin = 2.0
        use_inf = x1 == float("inf")

        tokens: list[str] = []
        for word in words:
            raw = str(word.get("text", "")).strip()
            if not raw or not any(ch.isdigit() for ch in raw):
                continue

            wx0 = float(word.get("x0", 0.0))
            wx1 = float(word.get("x1", wx0))

            if use_inf:
                # Colonne Credit: on autorise une marge a gauche pour recoller les milliers
                # quand le premier token ("1" dans "1 637,94") est legerement decale.
                in_col = wx0 >= (x0 - left_margin)
            else:
                # Colonne Debit: on accepte un peu a gauche (milliers decoupes) mais jamais dans Credit.
                in_col = ((x0 - left_margin) <= wx0) and (wx1 <= (x1 - right_margin))

            if in_col:
                tokens.append(raw)

        if not tokens:
            return None

        idx_dec = None
        for i in range(len(tokens) - 1, -1, -1):
            if "," in tokens[i]:
                idx_dec = i
                break

        if idx_dec is not None:
            merged = [tokens[idx_dec]]
            j = idx_dec - 1
            while j >= 0 and re.fullmatch(r"\d{1,3}", tokens[j]):
                merged.insert(0, tokens[j])
                j -= 1
            amount = parse_amount(" ".join(merged))
            if amount is not None:
                return float(amount)

        for tok in reversed(tokens):
            if not AMOUNT_TOKEN_RE.fullmatch(tok):
                continue
            amount = parse_amount(tok)
            if amount is not None:
                return float(amount)
        return None

    def _extract_amount_with_side_anywhere(
        self,
        words: list[dict[str, Any]],
        debit_x0: float,
        credit_x0: float,
    ) -> tuple[str, float] | None:
        candidates: list[tuple[float, float]] = []
        for i, word in enumerate(words):
            tok = str(word.get("text", "")).strip()
            if "," not in tok:
                continue
            if not re.fullmatch(r"\d{1,3}(?:,\d{2})", tok) and not re.fullmatch(r"\d+,\d{2}", tok):
                continue

            parts = [tok]
            j = i - 1
            while j >= 0:
                prev = str(words[j].get("text", "")).strip()
                if re.fullmatch(r"\d{1,3}", prev):
                    parts.insert(0, prev)
                    j -= 1
                    continue
                break

            amount = parse_amount(" ".join(parts))
            if amount is None:
                continue

            x_anchor = float(word.get("x0", 0.0))
            candidates.append((x_anchor, float(amount)))

        if not candidates:
            return None

        x_anchor, amount = candidates[-1]
        if abs(x_anchor - debit_x0) <= abs(x_anchor - credit_x0):
            return ("debit", amount)
        return ("credit", amount)

    def _is_skippable_label(self, text: str) -> bool:
        normalized = self._norm_text(text)
        if not normalized:
            return True
        return any(normalized.startswith(prefix) for prefix in SKIP_PREFIXES)

    def _is_table_terminator(self, text: str) -> bool:
        normalized = self._norm_text(text)
        return any(normalized.startswith(prefix) for prefix in TABLE_END_PREFIXES)

    def _is_total_operations_line(self, text: str) -> bool:
        return self._norm_text(text).startswith("total des operations")

    def _norm_token(self, token: str) -> str:
        ascii_token = (
            unicodedata.normalize("NFKD", token or "")
            .encode("ascii", "ignore")
            .decode("ascii")
            .upper()
        )
        return re.sub(r"[^A-Z0-9]", "", ascii_token)

    def _norm_text(self, text: str) -> str:
        normalized = (
            unicodedata.normalize("NFKD", text or "")
            .encode("ascii", "ignore")
            .decode("ascii")
            .lower()
        )
        return re.sub(r"\s+", " ", normalized).strip()
