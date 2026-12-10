# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import pandas as pd
import pdfplumber

from compta_helper_mcp.backend.services.bank_statement_native_parsing.base import BaseParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.utils.dates_amounts import parse_amount, parse_date


DATE_TOKEN_RE = re.compile(r"^\d{2}\.\d{2}$")


@dataclass
class _Columns:
    date_x0: float
    date_x1: float
    libelle_x0: float
    valeur_x0: float
    debit_x0: float
    credit_x0: float
    header_top: float


class LCLParser(BaseParser):
    """
    Parser LCL "banque" reconstruit par colonnes:
      - Date issue de la colonne DATE (dd.mm -> année du relevé)
      - Libellé issu de la colonne LIBELLE (avec continuation utile)
      - Débit/Crédit issus des colonnes DEBIT/CREDIT du PDF

    Export:
      - 1 ligne contrepartie (471...) + 1 ligne banque (512...) par opération
      - piece = compteur commun aux 2 lignes d'un même mouvement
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
        self.last_opening_balance_pdf_debit = 0.0
        self.last_opening_balance_pdf_credit = 0.0
        self.last_opening_balance_bank_debit = 0.0
        self.last_opening_balance_bank_credit = 0.0

    def parse_pdf(self, pdf_path: str) -> pd.DataFrame:
        self._reset_native_control_totals()
        self.last_opening_balance_pdf_debit = 0.0
        self.last_opening_balance_pdf_credit = 0.0
        self.last_opening_balance_bank_debit = 0.0
        self.last_opening_balance_bank_credit = 0.0
        ops: list[dict[str, Any]] = []
        text_lines: list[str] = []

        with pdfplumber.open(pdf_path) as pdf:
            if self.year_hint is None:
                self.year_hint = self._extract_year_hint(pdf)

            for page in pdf.pages:
                text_lines.extend((page.extract_text() or "").splitlines())
                words = page.extract_words() or []
                if not words:
                    continue

                cols = self._find_columns(words)
                if cols is None:
                    continue

                lines = self._group_lines(words)
                current: dict[str, Any] | None = None

                for line in lines:
                    ordered = sorted(line, key=lambda w: float(w["x0"]))
                    first = str(ordered[0].get("text", "")).strip() if ordered else ""

                    if DATE_TOKEN_RE.fullmatch(first):
                        # nouvelle opération -> flush précédente
                        self._flush_current(current, ops)

                        date_op = parse_date(first, year_hint=self.year_hint)
                        if date_op is None:
                            current = None
                            continue

                        libelle = self._extract_text_range(
                            ordered, cols.libelle_x0, cols.valeur_x0
                        )
                        debit_amt = self._extract_amount_range(
                            ordered, cols.debit_x0, cols.credit_x0
                        )
                        credit_amt = self._extract_amount_range(
                            ordered, cols.credit_x0, float("inf")
                        )

                        current = {
                            "date": date_op,
                            "libelle_parts": [libelle] if libelle else [],
                            "debit_pdf": float(debit_amt or 0.0),
                            "credit_pdf": float(credit_amt or 0.0),
                        }
                        continue

                    # Les sous-lignes (LIBELLE:, REF.CLIENT:, etc.) ne sont pas intégrées au
                    # libellé principal pour rester fidèle à la ligne d'opération.
                    continue

                self._flush_current(current, ops)

        if not ops:
            return pd.DataFrame(columns=self.export_columns)

        normalized_ops: list[dict[str, Any]] = []
        for op in ops:
            normalized_ops.append(
                {
                    "date_operation": op["date"],
                    "libelle": " ".join(op.get("libelle_parts", [])).strip(),
                    "debit": float(op.get("debit_pdf") or 0.0),
                    "credit": float(op.get("credit_pdf") or 0.0),
                }
            )

        self._set_native_control_totals_from_text_lines(bank_key="lcl", lines=text_lines)

        return self.build_accounting_df(
            normalized_ops,
            date_key="date_operation",
            libelle_key="libelle",
            debit_key="debit",
            credit_key="credit",
        )

    def _extract_year_hint(self, pdf: pdfplumber.PDF) -> int | None:
        for page in pdf.pages[:2]:
            txt = page.extract_text() or ""
            # ex: "du 01.08.2025 au 11.08.2025"
            m = re.search(r"du\s+\d{2}\.\d{2}\.(\d{4})\s+au\s+\d{2}\.\d{2}\.(\d{4})", txt, re.I)
            if m:
                return int(m.group(2))
            years = re.findall(r"20\d{2}", txt)
            if years:
                return int(years[0])
        return None

    def _find_columns(self, words: list[dict[str, Any]]) -> _Columns | None:
        by_text = {}
        for w in words:
            txt = str(w.get("text", "")).strip().upper()
            if txt in {"DATE", "LIBELLE", "VALEUR", "DEBIT", "CREDIT"}:
                by_text[txt] = w

        if not all(k in by_text for k in ("DATE", "LIBELLE", "VALEUR", "DEBIT", "CREDIT")):
            return None

        return _Columns(
            date_x0=float(by_text["DATE"]["x0"]),
            date_x1=float(by_text["DATE"]["x1"]),
            libelle_x0=float(by_text["DATE"]["x1"]) + 5.0,
            valeur_x0=float(by_text["VALEUR"]["x0"]),
            debit_x0=float(by_text["DEBIT"]["x0"]),
            credit_x0=float(by_text["CREDIT"]["x0"]),
            header_top=float(by_text["DATE"]["top"]),
        )

    def _group_lines(self, words: list[dict[str, Any]], y_tol: float = 1.7) -> list[list[dict[str, Any]]]:
        clusters: list[list[dict[str, Any]]] = []
        for w in words:
            top = float(w.get("top", 0.0))
            placed = False
            for c in clusters:
                if abs(float(c[0].get("top", 0.0)) - top) <= y_tol:
                    c.append(w)
                    placed = True
                    break
            if not placed:
                clusters.append([w])

        clusters.sort(key=lambda c: float(c[0].get("top", 0.0)))
        return clusters

    def _extract_text_range(self, words: list[dict[str, Any]], x0: float, x1: float) -> str:
        toks = [
            str(w.get("text", "")).strip()
            for w in words
            if x0 <= float(w.get("x0", 0.0)) < x1
        ]
        return " ".join(t for t in toks if t).strip()

    def _extract_amount_range(self, words: list[dict[str, Any]], x0: float, x1: float) -> float | None:
        toks = [
            str(w.get("text", "")).strip()
            for w in words
            if x0 <= float(w.get("x0", 0.0)) < x1
        ]
        numeric_tokens = [t for t in toks if any(ch.isdigit() for ch in t)]
        if not numeric_tokens:
            return None

        idx_dec = None
        for i in range(len(numeric_tokens) - 1, -1, -1):
            if "," in numeric_tokens[i]:
                idx_dec = i
                break

        if idx_dec is not None:
            parts = [numeric_tokens[idx_dec]]
            j = idx_dec - 1
            while j >= 0 and re.fullmatch(r"\d{1,3}", numeric_tokens[j]):
                parts.insert(0, numeric_tokens[j])
                j -= 1
            amt = parse_amount(" ".join(parts))
            if amt is not None:
                return float(amt)

        for tok in reversed(numeric_tokens):
            amt = parse_amount(tok)
            if amt is not None:
                return float(amt)

        return None

    def _is_ignorable_continuation(self, text: str) -> bool:
        up = text.upper().strip()
        if not up:
            return True

        prefixes = (
            "LIBELLE:",
            "REF.CLIENT:",
            "ID.CREANCIER:",
            "REF.MANDAT:",
            "PAYEUR INITIAL:",
            "CREANCIER INITIAL:",
            "DEBITEUR FINAL:",
            "ANCIEN SOLDE",
            "SOLDE INTERMEDIAIRE",
            "SOLDE EN EUROS",
            "TOTAUX",
            "ECRITURES DE LA PERIODE",
            "DATE",
            "VALEUR",
            "DEBIT",
            "CREDIT",
            "PAGE ",
        )
        return up.startswith(prefixes)

    def _flush_current(self, current: dict[str, Any] | None, ops: list[dict[str, Any]]) -> None:
        if not current:
            return

        libelle = " ".join(current.get("libelle_parts", [])).strip()
        if not libelle:
            return

        up = libelle.upper()
        if up.startswith("ANCIEN SOLDE"):
            # Conserve le solde d'ouverture pour les tests/controles,
            # sans l'exporter dans le DF final.
            self.last_opening_balance_pdf_debit += float(current.get("debit_pdf") or 0.0)
            self.last_opening_balance_pdf_credit += float(current.get("credit_pdf") or 0.0)
            self.last_opening_balance_bank_debit += float(current.get("credit_pdf") or 0.0)
            self.last_opening_balance_bank_credit += float(current.get("debit_pdf") or 0.0)
            return

        if up.startswith("SOLDE INTERMEDIAIRE") or up.startswith("SOLDE EN EUROS") or up.startswith("TOTAUX"):
            return

        debit_pdf = float(current.get("debit_pdf") or 0.0)
        credit_pdf = float(current.get("credit_pdf") or 0.0)
        if debit_pdf == 0.0 and credit_pdf == 0.0:
            return

        ops.append(current)
