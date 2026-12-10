# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

import re
import unicodedata
from typing import Any

import pandas as pd
import pdfplumber

from compta_helper_mcp.backend.services.bank_statement_native_parsing.base import BaseParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.utils.dates_amounts import parse_date_ddmmyyyy


DATE_FULL_RE = r"\d{2}/\d{2}/\d{4}"
AMOUNT_RE = r"(?:\d{1,3}(?:[ .\u202f]\d{3})*,\d{2}|\d+,\d{2})"
AMOUNT_TOKEN_RE = re.compile(rf"^{AMOUNT_RE}$")


class BoursoParser(BaseParser):
    def __init__(
        self,
        default_gl_account: str = "512000",
        counterparty_account: str = "471000",
    ) -> None:
        super().__init__(
            default_gl_account=default_gl_account,
            counterparty_account=counterparty_account,
        )

    def parse_pdf(self, pdf_path: str) -> pd.DataFrame:
        self._set_native_control_totals_from_pdf(bank_key="bourso", pdf_path=pdf_path)
        operations: list[dict[str, Any]] = []

        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                words = page.extract_words() or []
                if not words:
                    continue

                lines = self._group_lines(words)
                in_movements = False
                page_candidates: list[dict[str, Any]] = []
                for line_words in lines:
                    ordered = sorted(line_words, key=lambda w: float(w.get("x0", 0.0)))
                    tokens = [str(w.get("text", "")).strip() for w in ordered]
                    line = " ".join(t for t in tokens if t).strip()
                    if not line:
                        continue

                    compact = self._compact(line)

                    if "MOUVEMENTSENEUR" in compact:
                        in_movements = True
                        continue

                    if not in_movements:
                        continue

                    if (
                        "NOUVEAUSOLDEENEUR" in compact
                        or compact.startswith("NOUVEAUSOLDE")
                        or "MONTANTFRAISBANCAIRES" in compact
                        or "ARECEPTIONDUNEXTRAIT" in compact
                    ):
                        in_movements = False
                        continue

                    if compact.startswith("DATE") or compact.startswith("OPERATION"):
                        continue
                    if "LIBELLE" in compact and "VALEUR" in compact:
                        continue
                    if compact.startswith("SOLDEAU"):
                        continue

                    date_idx = [
                        i for i, tok in enumerate(tokens) if re.fullmatch(DATE_FULL_RE, tok)
                    ]
                    if len(date_idx) < 2:
                        continue

                    date_op = tokens[date_idx[0]]
                    dt = parse_date_ddmmyyyy(date_op)
                    if dt is None:
                        continue

                    label_tokens = tokens[date_idx[0] + 1 : date_idx[1]]
                    label = self._clean_label(" ".join(label_tokens))
                    if not label:
                        continue

                    amount_tok = None
                    amount_right = None
                    for w in reversed(ordered):
                        tok = str(w.get("text", "")).strip()
                        if AMOUNT_TOKEN_RE.fullmatch(tok):
                            amount_tok = tok
                            wx0 = float(w.get("x0", 0.0))
                            wx1 = float(w.get("x1", wx0))
                            amount_right = wx1
                            break

                    if amount_tok is None or amount_right is None:
                        continue

                    amount = self._parse_amount_fr(amount_tok)
                    if amount <= 0.0:
                        continue

                    page_candidates.append(
                        {
                            "date_operation": dt,
                            "libelle": label,
                            "amount": amount,
                            "amount_right": amount_right,
                        }
                    )

                split_x = self._infer_amount_split_x(
                    [float(c["amount_right"]) for c in page_candidates]
                )
                for cand in page_candidates:
                    if split_x is None:
                        side = self._infer_pdf_side(str(cand["libelle"]))
                    else:
                        side = "debit" if float(cand["amount_right"]) < split_x else "credit"
                    debit_pdf, credit_pdf = self._amount_to_pdf_sides(
                        side, float(cand["amount"])
                    )
                    operations.append(
                        {
                            "date_operation": cand["date_operation"],
                            "libelle": cand["libelle"],
                            "debit": debit_pdf,
                            "credit": credit_pdf,
                        }
                    )

        if not operations:
            return pd.DataFrame(columns=self.export_columns)

        return self.build_accounting_df(
            operations,
            date_key="date_operation",
            libelle_key="libelle",
            debit_key="debit",
            credit_key="credit",
        )

    def _amount_to_pdf_sides(self, side: str, amount: float) -> tuple[float, float]:
        # Return (debit_pdf, credit_pdf)
        if side == "credit":
            return 0.0, float(amount)
        return float(amount), 0.0

    def _infer_amount_split_x(self, positions: list[float]) -> float | None:
        if len(positions) < 2:
            return None
        sorted_pos = sorted(positions)
        gaps = [
            (sorted_pos[i + 1] - sorted_pos[i], i)
            for i in range(len(sorted_pos) - 1)
        ]
        max_gap, idx = max(gaps, key=lambda x: x[0])
        if max_gap < 8.0:
            return None
        return (sorted_pos[idx] + sorted_pos[idx + 1]) / 2.0

    def _infer_pdf_side(self, label: str) -> str:
        compact = self._compact(label)

        # Clear debit-side markers in Bourso statements.
        debit_markers = (
            "CARTE",
            "PRLV",
            "FRAIS",
            "VIRINST",
        )
        if any(tok in compact for tok in debit_markers):
            return "debit"

        # Most incoming reimbursements/transfers are VIR SEPA in these samples.
        if "VIRSEPA" in compact:
            return "credit"

        return "debit"

    def _clean_label(self, value: str | None) -> str:
        if not value:
            return ""

        label = re.sub(r"\s+", " ", str(value)).strip()

        label = re.sub(r"(?i)\b(VIR)(SEPA|INST)", r"\1 \2 ", label)
        label = re.sub(r"(?i)\b(FRAIS)(COMPTE)(PRO)", r"\1 \2 \3 ", label)
        label = re.sub(r"(?i)\b(EI)([A-Z])", r"\1 \2", label)
        label = re.sub(r"(?i)\b(VIR)(Regularisation)", r"\1 \2", label)
        label = re.sub(r"(?i)(Regularisation)(du)", r"\1 \2", label)
        label = re.sub(r"(?i)(du)(compte)", r"\1 \2", label)
        label = re.sub(r"(?i)(compte)(BOURSORAMA)", r"\1 \2", label)
        label = re.sub(r"(?i)([A-Z0-9])CB(\*|\b)", r"\1 CB\2", label)
        label = re.sub(r"(?i)(CARTE)(\d{2}/\d{2}/\d{2})", r"\1 \2", label)
        label = re.sub(r"(\d{2}/\d{2}/\d{2})([A-Z])", r"\1 \2", label)
        label = re.sub(r"(\d)(CB\*)", r"\1 \2", label)
        label = re.sub(r"(?i)(PRO)(\d{2}/)", r"\1 \2", label)
        label = re.sub(r"\b([A-Z]{3,8})\1\b", r"\1 \1", label)
        label = re.sub(r"\s+", " ", label).strip()
        return label

    def _parse_amount_fr(self, raw: str | None) -> float:
        if not raw:
            return 0.0
        txt = str(raw).replace("\u20ac", "").replace(" ", "").replace("\u202f", "")
        txt = txt.replace(".", "").replace(",", ".")
        try:
            return float(txt)
        except ValueError:
            return 0.0

    def _compact(self, value: str) -> str:
        txt = unicodedata.normalize("NFKD", str(value))
        txt = "".join(ch for ch in txt if not unicodedata.combining(ch))
        return re.sub(r"\s+", "", txt).upper()

    def _group_lines(
        self,
        words: list[dict[str, Any]],
        y_tol: float = 1.8,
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
