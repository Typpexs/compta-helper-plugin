# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Any

import pandas as pd
import pdfplumber

from compta_helper_mcp.backend.services.bank_statement_native_parsing.base import BaseParser


DATE_TOKEN_RE = re.compile(r"^\d{2}/\d{2}$")
FULL_DATE_RE = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
AMOUNT_RE = re.compile(r"^\d{1,3}(?: \d{3})*,\d{2}$")
CID_RE = re.compile(r"\(cid:\d+\)")
CCP_WORD_RE = re.compile(r"\bCCP\b")
NON_CCP_ACCOUNT_RE = re.compile(r"\b(?:LIVRET|PEL|CEL|LEP|LDD|LDDS|CSL)\b")


@dataclass
class _Columns:
    date_x0: float
    debit_x0: float
    debit_x1: float
    credit_x1: float

    @property
    def amount_zone_x0(self) -> float:
        return self.debit_x0 - 15.0

    @property
    def side_boundary(self) -> float:
        return (self.debit_x1 + self.credit_x1) / 2.0


class BanquePostaleParser(BaseParser):
    """
    Parser La Banque Postale native statements.

    A statement bundles several accounts (CCP plus savings accounts such as
    Livret A); only the CCP (Compte Courant Postal) operations are exported.
    Account sections are tracked from their header lines and each account
    block is bounded by "Ancien solde au" / "Nouveau solde au" lines.

    Operations print as "dd/mm LABEL amount" where the amount column decides
    the side: the header words Debit(EUR)/Credit(EUR) give the column x
    positions and amounts are right-aligned on them. PDF columns are read
    from the bank's point of view (PDF debit -> 512 credit and vice versa).
    Indented smaller-font lines below an operation are label continuations.

    The statement template font renders the accented "e" as an unmapped
    glyph, so template keywords are matched with that letter dropped as well
    (e.g. "TOTALDESOPRATIONS").
    """

    def parse_pdf(self, pdf_path: str) -> pd.DataFrame:
        self._set_native_control_totals_from_pdf(bank_key="banque_postal", pdf_path=pdf_path)
        operations: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None
        columns: _Columns | None = None
        in_ccp = False
        in_block = False
        previous_date: date | None = None

        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                words = page.extract_words() or []
                for line in self._group_lines(words):
                    line_text = " ".join(str(w.get("text", "")) for w in line)
                    compact = self._compact(line_text)
                    if not compact:
                        continue

                    header = self._parse_header_columns(line)
                    if header is not None:
                        columns = header
                        continue

                    if compact.startswith("ANCIENSOLDE"):
                        current = self._flush_current(current, operations)
                        in_block = True
                        block_start = self._parse_full_date(line_text)
                        if block_start is not None:
                            previous_date = block_start
                        continue

                    if self._is_block_end(compact):
                        current = self._flush_current(current, operations)
                        in_block = False
                        continue

                    if not in_block:
                        spaced = self._normalize_ascii(line_text).upper()
                        if "COMPTECOURANTPOSTAL" in compact or CCP_WORD_RE.search(spaced):
                            in_ccp = True
                            continue
                        if NON_CCP_ACCOUNT_RE.search(spaced) or "PARGNE" in compact:
                            in_ccp = False
                            continue

                    if not (in_block and in_ccp) or columns is None:
                        continue

                    first = line[0]
                    if (
                        DATE_TOKEN_RE.fullmatch(str(first.get("text", "")).strip())
                        and float(first.get("x0", 0.0)) <= columns.date_x0 + 20.0
                    ):
                        amount, side, amount_start = self._extract_amount(line, columns)
                        if amount is not None:
                            current = self._flush_current(current, operations)
                            date_operation = self._resolve_operation_date(
                                str(first.get("text", "")).strip(), previous_date
                            )
                            if date_operation is None:
                                continue
                            previous_date = date_operation
                            label = self._label_text(line[1:amount_start])
                            current = {
                                "date_operation": date_operation,
                                "libelle_parts": [label] if label else [],
                                "debit_pdf": amount if side == "debit" else 0.0,
                                "credit_pdf": amount if side == "credit" else 0.0,
                            }
                            continue

                    if current is not None and self._is_continuation(line, columns, compact):
                        continuation = self._label_text(line)
                        if continuation:
                            current.setdefault("libelle_parts", []).append(continuation)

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

    def _group_lines(self, words: list[dict[str, Any]], y_tol: float = 2.0) -> list[list[dict[str, Any]]]:
        clusters: list[list[dict[str, Any]]] = []
        for word in sorted(words, key=lambda w: (float(w.get("top", 0.0)), float(w.get("x0", 0.0)))):
            top = float(word.get("top", 0.0))
            if clusters and abs(float(clusters[-1][0].get("top", 0.0)) - top) <= y_tol:
                clusters[-1].append(word)
            else:
                clusters.append([word])
        for cluster in clusters:
            cluster.sort(key=lambda w: float(w.get("x0", 0.0)))
        return clusters

    def _parse_header_columns(self, line: list[dict[str, Any]]) -> _Columns | None:
        date_word: dict[str, Any] | None = None
        debit_word: dict[str, Any] | None = None
        credit_word: dict[str, Any] | None = None
        for word in line:
            token = self._compact(str(word.get("text", "")))
            if token == "DATE" and date_word is None:
                date_word = word
            elif token in {"DEBIT", "DBIT"}:
                debit_word = word
            elif token in {"CREDIT", "CRDIT"}:
                credit_word = word

        if date_word is None or debit_word is None or credit_word is None:
            return None

        return _Columns(
            date_x0=float(date_word["x0"]),
            debit_x0=float(debit_word["x0"]),
            debit_x1=float(debit_word["x1"]),
            credit_x1=float(credit_word["x1"]),
        )

    def _is_block_end(self, compact: str) -> bool:
        if compact.startswith("NOUVEAUSOLDE"):
            return True
        return compact.startswith("TOTALDESOP") and "RATIONS" in compact

    def _extract_amount(
        self, line: list[dict[str, Any]], columns: _Columns
    ) -> tuple[float | None, str | None, int]:
        amount_start = len(line)
        for index, word in enumerate(line):
            if float(word.get("x0", 0.0)) >= columns.amount_zone_x0:
                amount_start = index
                break

        amount_words = line[amount_start:]
        if not amount_words:
            return None, None, amount_start

        joined = " ".join(self._clean_text(str(w.get("text", ""))) for w in amount_words).strip()
        if not AMOUNT_RE.fullmatch(joined):
            return None, None, amount_start

        try:
            value = float(joined.replace(" ", "").replace(",", "."))
        except ValueError:
            return None, None, amount_start

        right_edge = float(amount_words[-1].get("x1", 0.0))
        side = "debit" if right_edge < columns.side_boundary else "credit"
        return value, side, amount_start

    def _is_continuation(self, line: list[dict[str, Any]], columns: _Columns, compact: str) -> bool:
        first_x0 = float(line[0].get("x0", 0.0))
        if not (columns.date_x0 + 20.0 < first_x0 < columns.amount_zone_x0):
            return False
        return not self._is_ignored_label(compact)

    def _label_text(self, words: list[dict[str, Any]]) -> str:
        joined = " ".join(self._clean_text(str(w.get("text", ""))) for w in words)
        return re.sub(r"\s{2,}", " ", joined).strip()

    def _flush_current(
        self, current: dict[str, Any] | None, operations: list[dict[str, Any]]
    ) -> None:
        if not current:
            return None

        debit_pdf = float(current.get("debit_pdf") or 0.0)
        credit_pdf = float(current.get("credit_pdf") or 0.0)
        if debit_pdf == 0.0 and credit_pdf == 0.0:
            return None

        libelle = re.sub(r"\s{2,}", " ", " - ".join(current.get("libelle_parts", []))).strip()
        if not libelle or self._is_ignored_label(self._compact(libelle)):
            return None

        operations.append(
            {
                "date_operation": current.get("date_operation"),
                "libelle": libelle,
                "debit_pdf": debit_pdf,
                "credit_pdf": credit_pdf,
            }
        )
        return None

    def _resolve_operation_date(self, token: str, previous_date: date | None) -> date | None:
        match = re.fullmatch(r"(\d{2})/(\d{2})", token)
        if match is None or previous_date is None:
            return None

        day, month = int(match.group(1)), int(match.group(2))
        for year in (previous_date.year, previous_date.year + 1):
            try:
                candidate = date(year, month, day)
            except ValueError:
                continue
            # Statements list operations chronologically; the year only
            # advances when the month wraps past the previous date.
            if candidate >= previous_date or month >= previous_date.month:
                return candidate
        return None

    def _parse_full_date(self, text: str) -> date | None:
        match = FULL_DATE_RE.search(text)
        if match is None:
            return None
        try:
            return date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
        except ValueError:
            return None

    def _clean_text(self, raw: str) -> str:
        # Unmapped glyphs (accented letters, apostrophes...) print as
        # "(cid:N)"; replacing them with a space keeps words separated.
        return re.sub(r"\s{2,}", " ", CID_RE.sub(" ", raw or "")).strip()

    def _normalize_ascii(self, text: str) -> str:
        cleaned = CID_RE.sub(" ", text or "")
        normalized = unicodedata.normalize("NFKD", cleaned)
        normalized = normalized.encode("ascii", "ignore").decode("ascii")
        return re.sub(r"\s+", " ", normalized).strip()

    def _compact(self, text: str) -> str:
        return re.sub(r"[^A-Z0-9]", "", self._normalize_ascii(text).upper())

    def _is_ignored_label(self, compact: str) -> bool:
        return compact.startswith(
            (
                "DATEOP",
                "DATEDEVALEUR",
                "ANCIENSOLDE",
                "NOUVEAUSOLDE",
                "TOTALDESOP",
                "PAGE",
            )
        )
