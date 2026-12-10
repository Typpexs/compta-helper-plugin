# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Dict, List

import pandas as pd
import pdfplumber

from compta_helper_mcp.backend.services.bank_statement_native_parsing.base import BaseParser
from compta_helper_mcp.backend.services.bank_statement_native_parsing.utils.dates_amounts import parse_amount, parse_date
from compta_helper_mcp.backend.services.bank_statement_parsing.models import ParsedBankStatementOperation
from compta_helper_mcp.backend.services.bank_statement_parsing.reconciliation import (
    OperationSideReconciler,
    StatementControlTotals,
)


DATE_RE = r"\d{2}\.\d{2}\.\d{2}"
AMOUNT_RE = r"(?:\d{1,3}(?:[ \u202f]\d{3})*,\d{2}|\d+,\d{2})"
AMOUNT_AT_END_RE = re.compile(rf"(?<![0-9.])({AMOUNT_RE})\s*$")


class BNPParser(BaseParser):
    """
    Parser BNP basé sur le texte brut (extract_text), robuste aux multi-lignes.

    Logique :
      - On lit les lignes de toutes les pages.
      - On détecte les sections (remises, virements reçus, virements émis, etc.)
        pour savoir si le montant va au DEBIT ou au CREDIT.
      - On construit une opération avec :
          date comptable, libellé (multi-lignes), date de valeur, montant.
      - On ne "flush" l'opération que quand on est sûr qu'elle est finie :
          * nouvelle date rencontrée
          * nouvelle section
          * fin de page / fichier
      - Les lignes de détails (EID, RNF, BEN, REF, …) sont bien rattachées.
    """

    def __init__(
        self,
        default_gl_account: str = "512000",
        counterparty_account: str = "471000",
        year_hint: int | None = None,
    ):
        super().__init__(
            default_gl_account=default_gl_account,
            counterparty_account=counterparty_account,
        )
        self.year_hint = year_hint

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    def parse_pdf(self, pdf_path: str) -> pd.DataFrame:
        self._set_native_control_totals_from_pdf(bank_key="bnp", pdf_path=pdf_path)
        rows_bank: List[Dict[str, Any]] = []
        pdf_debit_total: Decimal | None = None
        pdf_credit_total: Decimal | None = None

        with pdfplumber.open(pdf_path) as pdf:
            section_mode: str | None = None  # "credit" / "debit"
            current_op: Dict[str, Any] | None = None

            def flush_current():
                nonlocal current_op
                if not current_op:
                    return
                if current_op.get("amount") is None:
                    # on évite de créer des lignes sans montant
                    current_op = None
                    return

                amount = current_op["amount"]
                side_hint = (
                    self._infer_side_from_description(" ".join(current_op.get("desc", [])))
                    or current_op.get("section")
                    or current_op.get("amount_side")
                )
                debit, credit = self._amount_to_debit_credit(
                    amount,
                    current_op.get("section"),
                    side_hint,
                )

                libelle = self._beautify_label(" ".join(current_op.get("desc", [])))
                date_comp_str = current_op["date_comp"]
                date_val_str = current_op.get("date_val") or date_comp_str

                rows_bank.append(
                    {
                        "date_operation": parse_date(
                            date_comp_str, year_hint=self.year_hint
                        ),
                        "libelle": libelle,
                        "date_valeur": parse_date(
                            date_val_str, year_hint=self.year_hint
                        ),
                        "debit": debit,
                        "credit": credit,
                    }
                )
                current_op = None

            for page in pdf.pages:
                text = page.extract_text()
                if not text:
                    continue

                page_lines = text.splitlines()
                debit_col, credit_col = self._find_amount_columns(page_lines)

                for raw_line in page_lines:
                    line = raw_line.strip()
                    if not line:
                        continue

                    # version "compacte" pour matcher les mots-clés malgré l'absence d'espaces
                    up_no_spaces = line.replace(" ", "").upper()
                    total_operations = self._extract_total_operations(line, up_no_spaces)
                    if total_operations is not None:
                        pdf_debit_total, pdf_credit_total = total_operations

                    # ---------- 1) Sections (débit / crédit) ----------
                    if self._is_credit_section(up_no_spaces):
                        flush_current()
                        section_mode = "credit"
                        continue

                    if self._is_debit_section(up_no_spaces):
                        flush_current()
                        section_mode = "debit"
                        continue

                    # ---------- 2) Lignes à ignorer (entêtes, totaux, etc.) ----------
                    if self._is_ignorable_line(up_no_spaces):
                        # Cas particulier : "Soustotal... 230,00" qui sert pour la remise d'espèces
                        m_st = AMOUNT_AT_END_RE.search(line)
                        if m_st and current_op and current_op.get("amount") is None:
                            amt_str = m_st.group(1)
                            amt_val = parse_amount(amt_str) or 0.0
                            current_op["amount"] = amt_val
                            current_op["section"] = section_mode
                            current_op["amount_side"] = (
                                self._infer_side_from_description(
                                    " ".join(current_op.get("desc", []))
                                )
                                or current_op.get("amount_side")
                                or section_mode
                            )
                        continue

                    # ---------- 3) Ligne "date1 ... date2 montant" ----------
                    m_two_dates = re.match(
                        rf"^({DATE_RE})\s+(.*\S)\s+({DATE_RE})\s+({AMOUNT_RE})\s*$",
                        line,
                    )
                    if m_two_dates:
                        # une nouvelle opération commence -> on flush la précédente
                        flush_current()

                        d_comp, mid_desc, d_val, amt_str = m_two_dates.groups()
                        amount_val = parse_amount(amt_str) or 0.0
                        amount_side = (
                            self._infer_side_from_description(mid_desc)
                            or self._infer_amount_side(line, amt_str, debit_col, credit_col)
                        )

                        current_op = {
                            "date_comp": d_comp,
                            "date_val": d_val,
                            "amount": amount_val,
                            "desc": [mid_desc],
                            "section": section_mode,
                            "amount_side": amount_side or section_mode,
                        }
                        continue

                    # ---------- 4) Ligne "date montant" (clôture ou op seule) ----------
                    m_date_amt = re.match(rf"^({DATE_RE})\s+({AMOUNT_RE})\s*$", line)
                    if m_date_amt:
                        d_val, amt_str = m_date_amt.groups()
                        amount_val = parse_amount(amt_str) or 0.0
                        amount_side = self._infer_amount_side(
                            line, amt_str, debit_col, credit_col
                        )

                        if current_op and current_op.get("amount") is None:
                            # on complète l'opération en cours
                            current_op["date_val"] = d_val
                            current_op["amount"] = amount_val
                            current_op["section"] = section_mode
                            current_op["amount_side"] = (
                                self._infer_side_from_description(
                                    " ".join(current_op.get("desc", []))
                                )
                                or amount_side
                                or current_op.get("amount_side")
                                or section_mode
                            )
                        else:
                            # opération autonome (rare)
                            flush_current()
                            current_op = {
                                "date_comp": d_val,
                                "date_val": d_val,
                                "amount": amount_val,
                                "desc": [],
                                "section": section_mode,
                                "amount_side": (
                                    self._infer_side_from_description(line)
                                    or amount_side
                                    or section_mode
                                ),
                            }
                        continue

                    # ---------- 5) Ligne "date reste" : début d'opération ----------
                    m_start = re.match(rf"^({DATE_RE})\s+(.*)$", line)
                    if m_start:
                        d_comp, rest = m_start.groups()
                        # nouvelle opération -> on ferme la précédente
                        flush_current()

                        current_op = {
                            "date_comp": d_comp,
                            "date_val": None,
                            "amount": None,
                            "desc": [rest] if rest else [],
                            "section": section_mode,
                            "amount_side": self._infer_side_from_description(rest),
                        }
                        continue

                    # ---------- 6) Ligne sans date : détail du libellé ----------
                    if current_op is not None:
                        current_op.setdefault("desc", []).append(line)
                        if current_op.get("amount_side") is None:
                            current_op["amount_side"] = self._infer_side_from_description(line)
                    # sinon : info hors opération -> on ignore

            # fin de toutes les pages -> on flush la dernière
            flush_current()

        if not rows_bank:
            return pd.DataFrame(
                columns=["Date", "piece", "compte", "libelle", "ext", "debit", "credit"]
            )

        self._reconcile_rows_with_total_operations(
            rows_bank,
            pdf_debit_total=pdf_debit_total,
            pdf_credit_total=pdf_credit_total,
        )

        df_bank = pd.DataFrame(rows_bank)
        df_bank = df_bank[df_bank["libelle"].astype(str).str.strip() != ""]

        return self._to_accounting(df_bank)

    # ------------------------------------------------------------------ #
    # Helpers : détection des sections / lignes à ignorer
    # ------------------------------------------------------------------ #

    def _find_amount_columns(self, lines: list[str]) -> tuple[int | None, int | None]:
        debit_col: int | None = None
        credit_col: int | None = None

        for idx, raw in enumerate(lines):
            up = raw.upper()

            m_debit = re.search(r"D\s*E\s*B\s*I\s*T", up)
            if m_debit and debit_col is None:
                debit_col = m_debit.start()

            m_credit = re.search(r"C\s*R\s*E\s*D\s*I\s*T", up)
            if m_credit and credit_col is None:
                credit_col = m_credit.start()

            if m_debit and credit_col is None:
                m_credit_head = re.search(r"\bC\s*$", up)
                if m_credit_head:
                    credit_col = m_credit_head.start()
                    continue

                if idx + 1 < len(lines):
                    m_credit_next = re.search(r"R\s*E\s*D\s*I\s*T", lines[idx + 1].upper())
                    if m_credit_next:
                        credit_col = m_credit_next.start()

            if debit_col is not None and credit_col is not None:
                break

        return debit_col, credit_col

    def _extract_total_operations(
        self,
        line: str,
        up_no_spaces: str,
    ) -> tuple[Decimal, Decimal] | None:
        if not up_no_spaces.startswith("TOTALDESOPERATIONS"):
            return None

        amounts = re.findall(AMOUNT_RE, line)
        if len(amounts) < 2:
            return None
        return self._parse_decimal_amount(amounts[-2]), self._parse_decimal_amount(amounts[-1])

    def _parse_decimal_amount(self, raw: str) -> Decimal:
        normalized = str(raw).replace("\u202f", " ").replace(" ", "")
        normalized = normalized.replace(".", "").replace(",", ".")
        return Decimal(normalized).quantize(Decimal("0.01"))

    def _reconcile_rows_with_total_operations(
        self,
        rows_bank: list[dict[str, Any]],
        *,
        pdf_debit_total: Decimal | None,
        pdf_credit_total: Decimal | None,
    ) -> None:
        if pdf_debit_total is None or pdf_credit_total is None:
            return

        operations: list[ParsedBankStatementOperation] = []
        for index, row in enumerate(rows_bank):
            debit = self._row_decimal(row.get("debit"))
            credit = self._row_decimal(row.get("credit"))
            debit = debit if debit and debit != Decimal("0.00") else None
            credit = credit if credit and credit != Decimal("0.00") else None
            signed_amount = credit or -(debit or Decimal("0.00"))
            operations.append(
                ParsedBankStatementOperation(
                    index=index,
                    operation_date=row["date_operation"],
                    booking_date=row.get("date_valeur"),
                    label=str(row.get("libelle") or ""),
                    debit=debit,
                    credit=credit,
                    signed_amount=signed_amount,
                    currency="EUR",
                    source_page=0,
                    raw_row_text=str(row.get("libelle") or ""),
                )
            )

        reconciled = OperationSideReconciler().reconcile(
            operations,
            StatementControlTotals(
                # Native rows use operation semantics: PDF debit is outflow, PDF credit is inflow.
                debit_total=pdf_debit_total,
                credit_total=pdf_credit_total,
                source="bnp_native_total_operations",
                validation_required=True,
            ),
            bank_key="bnp",
        )

        for operation, row in zip(reconciled, rows_bank):
            row["debit"] = float(operation.debit or Decimal("0.00"))
            row["credit"] = float(operation.credit or Decimal("0.00"))

    def _row_decimal(self, value: Any) -> Decimal | None:
        if value is None:
            return None
        return Decimal(str(value)).quantize(Decimal("0.01"))

    def _infer_amount_side(
        self,
        raw_line: str,
        amount_str: str,
        debit_col: int | None,
        credit_col: int | None,
    ) -> str | None:
        if debit_col is None or credit_col is None:
            return None

        m_amount = re.search(
            rf"(?<![0-9.])({re.escape(amount_str)})\s*$",
            raw_line,
        )
        if not m_amount:
            m_amount = AMOUNT_AT_END_RE.search(raw_line)
            if not m_amount:
                return None

        amount_col = m_amount.start(1)
        if abs(amount_col - debit_col) <= abs(amount_col - credit_col):
            return "credit"
        return "debit"

    def _infer_side_from_description(self, text: str | None) -> str | None:
        if not text:
            return None

        up = str(text).upper()
        compact = (
            up.replace(" ", "")
            .replace(".", "")
            .replace("/", "")
            .replace("-", "")
            .replace("'", "")
            .replace("É", "E")
            .replace("È", "E")
            .replace("Ê", "E")
            .replace("À", "A")
            .replace("Â", "A")
            .replace("Î", "I")
            .replace("Ï", "I")
            .replace("Ô", "O")
            .replace("Ù", "U")
            .replace("Û", "U")
            .replace("Ç", "C")
        )

        if (
            any(token in compact for token in ("RMBT", "REMBT", "REMBOURSEMENT", "REMBOURST", "REMBOUR"))
            and any(token in compact for token in ("PRLV", "PRELEV"))
        ):
            return "credit"

        if "ANNPRLV" in compact or ("ANNULATION" in compact and any(token in compact for token in ("PRLV", "PRELEV"))):
            return "credit"

        if "VIRCPTEACPTERECU" in compact or ("VIRCPTEACPTE" in compact and "RECU" in compact):
            return "credit"

        if "VIRCPTEACPTEEMIS" in compact or ("VIRCPTEACPTE" in compact and "EMIS" in compact):
            return "debit"

        if any(token in compact for token in ("VIRSCTINSTRECU", "VIRINSTRECU", "INSTRECU")):
            return "credit"

        if any(token in compact for token in ("PRLV", "PRELEV")):
            return "debit"

        if "CHEQUE" in compact and "IMPAY" in compact:
            return "debit"

        credit_tokens = [
            "RETROCESSION",
            "REMCARTE",
            "REMISE",
            "VIRSEPARECU",
            "VIREMENTRECU",
            "VIRSCTINSTRECU",
            "VIRINSTRECU",
            "RMBT",
            "REMBT",
            "REMBOURST",
            "REMBOURSEMENT",
            "VERSEMENT",
            "DEPOT",
        ]
        if any(tok in compact for tok in credit_tokens):
            return "credit"

        debit_tokens = [
            "FACTURE",
            "CARTE",
            "PRLV",
            "PRELEV",
            "VIREMENTSEMIS",
            "VIREMENTSEPAEMIS",
            "ECHEANCE",
            "COMMISSION",
            "CHEQUE",
            "FRAIS",
            "VIREMENTFAVEURTIERS",
            "VIRFAVEURTIERS",
            "PAIEMENT",
        ]
        if any(tok in compact for tok in debit_tokens):
            return "debit"

        return None

    def _is_credit_section(self, up_no_spaces: str) -> bool:
        """
        Sections où les montants sont des CREDITS (entrées d'argent).
        """
        keywords = [
            "REMISESD'ESPECES",
            "REMISESD'ESPÈCES",
            "REMISESDECHEQUES",
            "REMISESDECARTES",
            "VIREMENTSRECUS",
            "VIREMENTSREÇUS",
        ]
        return any(k in up_no_spaces for k in keywords)

    def _is_debit_section(self, up_no_spaces: str) -> bool:
        """
        Sections où les montants sont des DEBITS (sorties d'argent).
        """
        keywords = [
            "PAIEMENTSPARCARTES",
            "VIREMENTSEMIS",
            "VIREMENTSÉMIS",
            "CHEQUESEMIS",
            "PRELEVEMENTS,AMORTISSEMENTSDEPRETS",
            "PRELEVEMENTSAMORTISSEMENTSDEPRETS",
            "AUTRESOPERATIONSDEBIT",
        ]
        return any(k in up_no_spaces for k in keywords)

    def _is_ignorable_line(self, up_no_spaces: str) -> bool:
        """
        Lignes d'entête / totaux / mentions légales.
        """
        if "SOUSTOTAL" in up_no_spaces or "SOUSTOTAL..." in up_no_spaces:
            return True
        if up_no_spaces.startswith("TOTALDESOPERATIONS"):
            return True
        if up_no_spaces.startswith("SOLDECREDITEUR"):
            return True
        if up_no_spaces.startswith("SOLDEAU"):
            return True
        if up_no_spaces.startswith("PERIODEDU"):
            return True
        if "RELEVEDEVOTRECOMPTE" in up_no_spaces:
            return True
        if "TITULAIREDUCOMPTE" in up_no_spaces:
            return True
        if up_no_spaces.startswith("RIB:") or up_no_spaces.startswith("IBAN:") or up_no_spaces.startswith("BIC:"):
            return True
        if up_no_spaces.startswith("BNPPARIBASSA"):
            return True
        # numéros de page type "P. 1/11", quel que soit le nombre de pages
        if re.fullmatch(r"P\.?\s*\d+\s*/\s*\d+", up_no_spaces):
            return True
        return False

    # ------------------------------------------------------------------ #
    # Helpers : montant -> débit / crédit
    # ------------------------------------------------------------------ #

    def _amount_to_debit_credit(
        self,
        amount: float,
        section_mode: str | None,
        amount_side: str | None = None,
    ) -> tuple[float, float]:
        """
        Affecte le montant en débit ou crédit selon la section.
        Par défaut (section inconnue) -> crédit.
        """
        side = amount_side or section_mode
        if side == "debit":
            return float(amount), 0.0
        return 0.0, float(amount)

    # ------------------------------------------------------------------ #
    # Nettoyage des libellés
    # ------------------------------------------------------------------ #

    def _beautify_label(self, s: str) -> str:
        """
        Nettoie et rend lisibles les libellés BNP.

        - Coupe tout ce qui ressemble à du pied de page / en-tête de page
          (numéro client, texte légal, coordonnées, etc.)
        - Ajoute des espaces autour des '/' et devant certains mots-clés
          (SEPA, EMIS, SCT, INST, MOTIF, BEN, REF, EID, RNF, etc.)
        """

        if not s:
            return ""

        # --- 1) Couper les morceaux de pied de page / entêtes qui ont fuité dans le libellé ---

        cut_patterns = [
            r"Solde\s*cr[eé]diteur.*",
            r"Soldecrediteur.*",
            r"DATE\s+DATEDE\s+NATURE\s*DES\s*OPERATIONS.*",
            r"\d{3,5}\s*\(\s*service\s*gratuit\s*\+?\s*prix\s*appel\s*\).*",
            r"\b\d{10,}\b\s*\(\s*service\s*gratuit\s*\+?\s*prix\s*appel\s*\).*",
        ]

        for pattern in cut_patterns:
            match = re.search(pattern, s, flags=re.IGNORECASE)
            if match:
                s = s[: match.start()]
                break  # on coupe au premier marqueur trouvé

        # Si après découpe il ne reste plus rien
        s = s.strip()
        if not s:
            return ""

        # --- 2) Mise en forme des séparateurs et mots-clés ---

        # Espace autour de "/"
        s = s.replace("/", " /")

        # Mots-clés de structure du format BNP à séparer quand ils sont collés :
        # types d'opérations, marqueurs de champs SEPA et mois. Aucun mot issu
        # d'un libellé ou d'un tiers particulier.
        tokens = [
            "VIREMENT", "SEPA", "REMISE", "ESPECES", "EMIS", "VIR", "SCT", "INST",
            "MOTIF", "DECEMBRE", "JANVIER", "FEVRIER", "FÉVRIER", "MARS", "AVRIL",
            "MAI", "JUIN", "JUILLET", "AOUT", "AOÛT", "SEPTEMBRE", "OCTOBRE", "NOVEMBRE",
            "BEN", "REF", "EID", "IID", "SDT", "RNF", "LIB", "ECH",
            "PID", "CHEQUE", "CARTE", "BORDEREAU", "CHEQUES"
        ]

        # On insère un espace devant ces tokens s'ils sont collés
        for tok in tokens:
            # (?<! ) = pas déjà précédé d'un espace
            s = re.sub(rf"(?<! )({tok})", r" \1", s)

        # Les marqueurs de champs SEPA sont suivis de leur valeur sans espace
        s = re.sub(r"RNF([A-Za-z0-9])", r"RNF \1", s)
        s = re.sub(r"REF([A-Za-z0-9])", r"REF \1", s)
        s = re.sub(r"LIB([A-Za-z])", r"LIB \1", s)
        s = re.sub(r"MOTIF([A-Za-z])", r"MOTIF \1", s)
        s = re.sub(r"SEPA([A-Za-z])", r"SEPA \1", s)
        s = re.sub(r"R EMIS E", r"REMISE", s)
        s = re.sub(r"BEN([A-Z])", r"BEN \1", s)

        s = re.sub(r"/\s*SDT([A-Za-z0-9]+)", r"/ SDT \1", s)
        s = re.sub(r"/\s*EID([A-Za-z0-9]+)", r"/ EID \1", s)
        s = re.sub(r"/\s*PID([A-Za-z0-9]+)", r"/ PID \1", s)
        s = re.sub(r"/\s*IID([A-Za-z0-9]+)", r"/ IID \1", s)
        for key in ["PID", "IID", "SDT", "EID"]:
            s = re.sub(rf"/\s*{key}\b[^/]*", "", s)

        # Nettoyage des multiples espaces
        s = re.sub(r"\s{2,}", " ", s)

        return s.strip()

    # ------------------------------------------------------------------ #
    # Transformation en écritures 471 / 512
    # ------------------------------------------------------------------ #

    def _to_accounting(self, df_bank: pd.DataFrame) -> pd.DataFrame:
        if df_bank is None or df_bank.empty:
            return pd.DataFrame(columns=self.export_columns)
        return self.build_accounting_df_from_bank_df(
            df_bank,
            date_col="date_operation",
            libelle_col="libelle",
            debit_col="debit",
            credit_col="credit",
        )
