# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re
import unicodedata

from compta_helper_mcp.backend.services.bank_statement_parsing.amount_anchored_geometry import (
    estimate_polygon_x_slope_from_rows,
)
from compta_helper_mcp.backend.services.bank_statement_parsing.models import (
    NormalizedOcrRow,
    ParsedBankStatementOperation,
)
from compta_helper_mcp.backend.services.bank_statement_parsing.text_normalization import (
    fold_unicode_dashes,
)


AMOUNT_TEXT_RE = r"(?:\d{1,3}(?:[ .\u202f]\d{3})*|\d+)(?:[,.]\d{2})"
AMOUNT_TOKEN_RE = re.compile(rf"(?<![\d/.,])(?P<amount>{AMOUNT_TEXT_RE})(?![./]\d)")


@dataclass(frozen=True, slots=True)
class StatementControlTotals:
    debit_total: Decimal | None = None
    credit_total: Decimal | None = None
    opening_balance: Decimal | None = None
    closing_balance: Decimal | None = None
    opening_balance_side: str | None = None
    closing_balance_side: str | None = None
    source: str | None = None
    validation_required: bool = False


@dataclass(frozen=True, slots=True)
class SideHint:
    side: str | None = None
    confidence: float = 0.0
    score_debit: int = 0
    score_credit: int = 0
    reasons: tuple[str, ...] = ()
    ambiguous: bool = False

    def score_for(self, side: str) -> int:
        if side == "debit":
            return self.score_debit
        if side == "credit":
            return self.score_credit
        return 0


class BankStatementLabelSideClassifier:
    def infer_side(self, text: str | None, *, bank_key: str | None = None) -> str | None:
        return self.infer_hint(text, bank_key=bank_key).side

    def infer_hint(self, text: str | None, *, bank_key: str | None = None) -> SideHint:
        if not text:
            return SideHint()

        compact = _compact(text)
        if not compact:
            return SideHint()

        score_debit = 0
        score_credit = 0
        reasons: list[str] = []

        def add_debit(score: int, reason: str) -> None:
            nonlocal score_debit
            score_debit += score
            reasons.append(reason)

        def add_credit(score: int, reason: str) -> None:
            nonlocal score_credit
            score_credit += score
            reasons.append(reason)

        has_refund = any(token in compact for token in ("RMBT", "REMBT", "REMBOURSEMENT", "REMBOURST", "REMBOUR"))
        has_refunded_expense = any(token in compact for token in ("PRLV", "PRELEV", "CARTE", "CHEQUE"))
        if has_refund and has_refunded_expense:
            add_credit(12, "refund_of_expense")
        elif "ANNPRLV" in compact or ("ANNULATION" in compact and any(token in compact for token in ("PRLV", "PRELEV"))):
            add_credit(12, "cancelled_direct_debit")
        elif "RETROCESSION" in compact:
            add_credit(12, "retrocession")
        elif "REMISE" in compact and "CARTE" in compact:
            add_credit(12, "card_remittance")
        elif any(token in compact for token in ("PRLV", "PRELEV")):
            add_debit(10, "direct_debit")
        else:
            self._score_tokens(
                compact,
                credit_tokens=(
                    "REMBT",
                    "RMBT",
                    "REMBOURSEMENT",
                    "REMBOURST",
                    "ANNULATION",
                    "RETOUR",
                    "RETROCESSION",
                    "VERSEMENT",
                    "DEPOT",
                    "ANNPRLV",
                    "VIREMENTRECU",
                    "VIRRECU",
                    "VIRSEPARECU",
                    "VIRSCTINSTRECU",
                    "VIRINSTRECU",
                    "INSTRECU",
                    "REMISE",
                    "REMCARTE",
                ),
                debit_tokens=(
                    "PRLV",
                    "PRELEVEMENT",
                    "PRELEV",
                    "CARTE",
                    "CHEQUE",
                    "FRAIS",
                    "COMMISSION",
                    "ECHEANCE",
                    "PAIEMENT",
                    "COTISATION",
                    "FACTURE",
                    "VIREMENTEMIS",
                    "VIREMENTSEPAEMIS",
                    "VIREMENTSEMIS",
                    "VIRSCTINSTEMIS",
                    "VIRINSTEMIS",
                    "VIREMENTFAVEURTIERS",
                    "VIRFAVEURTIERS",
                ),
                add_credit=add_credit,
                add_debit=add_debit,
                reason_prefix="generic",
            )

        if bank_key == "bnp":
            self._score_bnp_side(compact, add_credit=add_credit, add_debit=add_debit)
        if bank_key == "bourso":
            self._score_bourso_side(compact, add_credit=add_credit, add_debit=add_debit)
        if bank_key == "lcl":
            self._score_lcl_side(compact, add_credit=add_credit, add_debit=add_debit)
        if bank_key == "societe_general":
            self._score_societe_generale_side(compact, add_credit=add_credit, add_debit=add_debit)

        return self._build_hint(score_debit, score_credit, reasons)

    def _score_tokens(
        self,
        compact: str,
        *,
        credit_tokens: tuple[str, ...],
        debit_tokens: tuple[str, ...],
        add_credit,
        add_debit,
        reason_prefix: str,
        score: int = 4,
    ) -> None:
        for token in credit_tokens:
            if token in compact:
                add_credit(score, f"{reason_prefix}:credit:{token}")
        for token in debit_tokens:
            if token in compact:
                add_debit(score, f"{reason_prefix}:debit:{token}")

    def _score_bnp_side(self, compact: str, *, add_credit, add_debit) -> None:
        self._score_tokens(
            compact,
            credit_tokens=(
                "REMCARTE",
                "REMISE",
                "VIREMENTRECU",
                "VIRSEPARECU",
                "VIRSCTINSTRECU",
                "VIRINSTRECU",
                "INSTRECU",
                "VIRCPTEACPTERECU",
                "REMBOURST",
                "REMBOURSEMENT",
                "VERSEMENT",
                "DEPOT",
            ),
            debit_tokens=(
                "FACTURE",
                "CARTE",
                "CAR1E",
                "CARTEN",
                "PRLV",
                "PRELEV",
                "VIREMENTSEMIS",
                "VIREMENTSEPAEMIS",
                "VIRSCTINSTEMIS",
                "VIRINSTEMIS",
                "VIRCPTEACPTEEMIS",
                "ECHEANCE",
                "COMMISSION",
                "CHEQUE",
                "FRAIS",
                "VIREMENTFAVEURTIERS",
                "VIRFAVEURTIERS",
                "PAIEMENT",
            ),
            add_credit=add_credit,
            add_debit=add_debit,
            reason_prefix="bnp",
            score=5,
        )

    def _score_bourso_side(self, compact: str, *, add_credit, add_debit) -> None:
        self._score_tokens(
            compact,
            credit_tokens=("VIRSEPA",),
            debit_tokens=("CARTE", "PRLV", "FRAIS", "VIRINST"),
            add_credit=add_credit,
            add_debit=add_debit,
            reason_prefix="bourso",
            score=5,
        )

    def _score_lcl_side(self, compact: str, *, add_credit, add_debit) -> None:
        self._score_tokens(
            compact,
            credit_tokens=(
                "VIRSEPA",
                "VIREMENTRECU",
                "VERSEMENT",
                "VOTREVERS",
            ),
            debit_tokens=(
                "RELEVELCR",
                "REGULARRETE",
                "TRAITIRREG",
                "PRLV",
                "PRELEV",
                "COMMISSION",
                "COMMISSIONS",
                "IMPAYE",
                "FRAIS",
                "VIRTVERS",
            ),
            add_credit=add_credit,
            add_debit=add_debit,
            reason_prefix="lcl",
            score=5,
        )

    def _score_societe_generale_side(self, compact: str, *, add_credit, add_debit) -> None:
        self._score_tokens(
            compact,
            credit_tokens=(
                "VIRINSTRE",
                "VIRINSTALRE",
                "VIREMENTRECU",
            ),
            debit_tokens=(
                "CARTE",
                "VIREUROPEENEMIS",
                "VIREMENTEMIS",
                "PRELEVEMENT",
                "PRLV",
            ),
            add_credit=add_credit,
            add_debit=add_debit,
            reason_prefix="societe_generale",
            score=5,
        )

    def _build_hint(self, score_debit: int, score_credit: int, reasons: list[str]) -> SideHint:
        if score_debit == 0 and score_credit == 0:
            return SideHint()

        score_delta = abs(score_debit - score_credit)
        if score_delta <= 1 and score_debit > 0 and score_credit > 0:
            return SideHint(
                side=None,
                confidence=0.0,
                score_debit=score_debit,
                score_credit=score_credit,
                reasons=tuple(reasons),
                ambiguous=True,
            )

        side = "debit" if score_debit > score_credit else "credit"
        confidence = min(0.99, 0.55 + (score_delta / 20))
        return SideHint(
            side=side,
            confidence=confidence,
            score_debit=score_debit,
            score_credit=score_credit,
            reasons=tuple(reasons),
            ambiguous=False,
        )


class StatementControlTotalExtractor:
    def extract(self, *, bank_key: str, rows: list[NormalizedOcrRow]) -> StatementControlTotals:
        generic = self._extract_generic(rows)
        if bank_key == "bnp":
            return self._merge(generic, self._extract_bnp(rows))
        if bank_key == "banque_populaire":
            return self._merge(generic, self._extract_banque_populaire(rows))
        if bank_key == "bami":
            return self._merge(generic, self._extract_bami(rows))
        if bank_key == "credit_agricole":
            credit_agricole = self._extract_credit_agricole(rows)
            merged = self._merge(generic, credit_agricole)
            if credit_agricole.source and "unreliable" in credit_agricole.source:
                return StatementControlTotals(
                    debit_total=merged.debit_total,
                    credit_total=merged.credit_total,
                    opening_balance=merged.opening_balance,
                    closing_balance=merged.closing_balance,
                    opening_balance_side=merged.opening_balance_side,
                    closing_balance_side=merged.closing_balance_side,
                    source=merged.source,
                    validation_required=False,
                )
            return merged
        if bank_key == "pouyanne":
            return self._merge(generic, self._extract_pouyanne(rows))
        if bank_key == "qonto":
            return self._merge(generic, self._extract_qonto(rows))
        if bank_key == "societe_general":
            return self._merge(generic, self._extract_societe_generale(rows))
        if bank_key == "lcl":
            return self._merge(generic, self._extract_lcl(rows))
        if bank_key == "ccf":
            return self._merge(generic, self._extract_ccf(rows))
        if bank_key == "cic":
            return self._merge(generic, self._extract_cic(rows))
        if bank_key == "banque_postal":
            # No generic fallback: every account block (CCP and savings)
            # prints its own totals and balances, so unscoped generic
            # matches would leak savings-account figures.
            return self._extract_banque_postale(rows)
        return generic

    def _extract_generic(self, rows: list[NormalizedOcrRow]) -> StatementControlTotals:
        debit_total: Decimal | None = None
        credit_total: Decimal | None = None
        opening_balance: Decimal | None = None
        closing_balance: Decimal | None = None
        opening_balance_side: str | None = None
        closing_balance_side: str | None = None
        source_parts: list[str] = []

        ordered_rows = sorted(rows, key=lambda row: (row.page, row.row_index))
        for row in ordered_rows:
            compact = _compact(row.text)
            amounts = self._amounts(row.text)
            if not amounts:
                continue

            if self._is_opening_balance_label(compact):
                signed, side = self._signed_balance_from_row(row.text, amounts[-1])
                if signed is not None:
                    opening_balance = signed
                    opening_balance_side = side
                    source_parts.append("opening_balance")
                continue

            if self._is_closing_balance_label(compact):
                signed, side = self._signed_balance_from_row(row.text, amounts[-1])
                if signed is not None:
                    closing_balance = signed
                    closing_balance_side = side
                    source_parts.append("closing_balance")
                continue

            if compact.startswith("TOTALDESOPERATIONS") and len(amounts) >= 2:
                debit_total = amounts[-2]
                credit_total = amounts[-1]
                source_parts.append("total_des_operations")
                continue

            if "TOTAUXDESMOUVEMENTS" in compact and len(amounts) >= 2:
                debit_total = amounts[-2]
                credit_total = amounts[-1]
                source_parts.append("totaux_des_mouvements")
                continue

            if (compact == "TOTAUX" or compact.startswith("TOTAUX")) and len(amounts) >= 2:
                debit_total = amounts[-2]
                credit_total = amounts[-1]
                source_parts.append("totaux")
                continue

        balance_reliable = (
            opening_balance is not None
            and closing_balance is not None
            and opening_balance_side is not None
            and closing_balance_side is not None
        )
        movement_reliable = debit_total is not None and credit_total is not None
        return StatementControlTotals(
            debit_total=debit_total,
            credit_total=credit_total,
            opening_balance=opening_balance,
            closing_balance=closing_balance,
            opening_balance_side=opening_balance_side,
            closing_balance_side=closing_balance_side,
            source="+".join(dict.fromkeys(source_parts)) or None,
            validation_required=movement_reliable or balance_reliable,
        )

    def _extract_cic(self, rows: list[NormalizedOcrRow]) -> StatementControlTotals:
        debit_total: Decimal | None = None
        credit_total: Decimal | None = None

        ordered_rows = sorted(rows, key=lambda row: (row.page, row.row_index))
        for row in ordered_rows:
            compact = _compact(row.text)
            if not compact.startswith("TOTALDESMOUVEMENTS"):
                continue
            # Banque Populaire-style per-side wording is handled elsewhere;
            # the CIC line carries the debit and credit totals side by side.
            if "CREDITEURS" in compact or "DEBITEURS" in compact:
                continue
            amounts = self._amounts(row.text)
            if len(amounts) >= 2:
                debit_total = amounts[-2]
                credit_total = amounts[-1]

        return StatementControlTotals(
            debit_total=debit_total,
            credit_total=credit_total,
            source="cic_total_des_mouvements" if debit_total is not None else None,
            validation_required=debit_total is not None and credit_total is not None,
        )

    def _extract_banque_postale(self, rows: list[NormalizedOcrRow]) -> StatementControlTotals:
        # La Banque Postale statements bundle the CCP with savings accounts
        # (Livret A, LDDS...); each account block carries its own "Ancien
        # solde" / "Total des operations" / "Nouveau solde" lines. Only the
        # CCP blocks feed the control totals, so the account sections are
        # tracked the same way the native parser does. The statement font
        # drops the accented "e", hence the "TOTALDESOPRATIONS" spelling.
        debit_total: Decimal | None = None
        credit_total: Decimal | None = None
        opening_balance: Decimal | None = None
        closing_balance: Decimal | None = None
        opening_balance_side: str | None = None
        closing_balance_side: str | None = None
        in_ccp = False
        in_block = False

        ordered_rows = sorted(rows, key=lambda row: (row.page, row.row_index))
        for row in ordered_rows:
            compact = _compact(row.text)
            if not compact:
                continue

            if compact.startswith("ANCIENSOLDE"):
                in_block = True
                if in_ccp and opening_balance is None:
                    amounts = self._amounts(row.text)
                    if amounts:
                        signed, side = self._signed_balance_from_row(row.text, amounts[-1])
                        if signed is not None:
                            opening_balance = signed
                            opening_balance_side = side
                continue

            if compact.startswith("TOTALDESOP") and "RATIONS" in compact:
                if in_ccp:
                    amounts = self._amounts(row.text)
                    if len(amounts) >= 2:
                        debit_total = (debit_total or Decimal("0")) + amounts[-2]
                        credit_total = (credit_total or Decimal("0")) + amounts[-1]
                continue

            if compact.startswith("NOUVEAUSOLDE"):
                if in_ccp:
                    amounts = self._amounts(row.text)
                    if amounts:
                        signed, side = self._signed_balance_from_row(row.text, amounts[-1])
                        if signed is not None:
                            closing_balance = signed
                            closing_balance_side = side
                in_block = False
                continue

            if not in_block:
                spaced = _normalize_ascii(row.text).upper()
                if "COMPTECOURANTPOSTAL" in compact or re.search(r"\bCCP\b", spaced):
                    in_ccp = True
                elif re.search(r"\b(?:LIVRET|PEL|CEL|LEP|LDD|LDDS|CSL)\b", spaced) or "PARGNE" in compact:
                    in_ccp = False

        return StatementControlTotals(
            debit_total=debit_total,
            credit_total=credit_total,
            opening_balance=opening_balance,
            closing_balance=closing_balance,
            opening_balance_side=opening_balance_side,
            closing_balance_side=closing_balance_side,
            source="banque_postale_ccp_total_des_operations" if debit_total is not None else None,
            validation_required=debit_total is not None and credit_total is not None,
        )

    def _extract_bnp(self, rows: list[NormalizedOcrRow]) -> StatementControlTotals:
        debit_total: Decimal | None = None
        credit_total: Decimal | None = None
        operation_header_seen = False
        ordered_rows = sorted(rows, key=lambda row: (row.page, row.row_index))
        operation_header_count = sum(
            1
            for row in ordered_rows
            if "NATUREDESOPERATIONS" in _compact(row.text)
        )
        if operation_header_count > 1:
            return StatementControlTotals(
                debit_total=None,
                credit_total=None,
                source="bnp_summary_multiple_statements",
                validation_required=False,
            )

        for index, row in enumerate(ordered_rows):
            compact = _compact(row.text)
            if "NATUREDESOPERATIONS" in compact:
                operation_header_seen = True
            if operation_header_seen:
                break

            if compact == "DEBIT":
                debit_total = self._next_amount(ordered_rows, index)
            elif compact == "CREDIT":
                credit_total = self._next_amount(ordered_rows, index)

        return StatementControlTotals(
            debit_total=debit_total,
            credit_total=credit_total,
            source="bnp_summary",
            validation_required=debit_total is not None and credit_total is not None,
        )

    def _extract_banque_populaire(self, rows: list[NormalizedOcrRow]) -> StatementControlTotals:
        debit_total = Decimal("0.00")
        credit_total = Decimal("0.00")
        found_debit = False
        found_credit = False
        total_label_pages: set[int] = set()
        matched_total_pages: set[int] = set()
        for row in rows:
            compact = _compact(row.text)
            amounts = self._banque_populaire_total_amounts(row.text)
            if "TOTALDESMOUVEMENTSCREDITEURS" in compact:
                total_label_pages.add(row.page)
                if "SOLDE" in compact and len(amounts) > 1:
                    continue
                if not amounts:
                    continue
                credit_total += amounts[-1]
                found_credit = True
                matched_total_pages.add(row.page)
            elif "TOTALDESMOUVEMENTSDEBITEURS" in compact:
                total_label_pages.add(row.page)
                if "SOLDE" in compact and len(amounts) > 1:
                    continue
                if not amounts:
                    continue
                debit_total += amounts[-1]
                found_debit = True
                matched_total_pages.add(row.page)
        has_partial_multi_statement_totals = len(total_label_pages) > 1 and bool(total_label_pages - matched_total_pages)
        return StatementControlTotals(
            debit_total=debit_total.quantize(Decimal("0.01")) if found_debit else None,
            credit_total=credit_total.quantize(Decimal("0.01")) if found_credit else None,
            source="banque_populaire_summary",
            validation_required=found_debit and found_credit and not has_partial_multi_statement_totals,
        )

    def _banque_populaire_total_amounts(self, text: str) -> list[Decimal]:
        normalized = re.sub(r"(?<!\d)\.(?=\d+[,.]\d{2}\b)", "", _normalize_ascii(text))
        normalized = re.sub(r"(?<=\d)\.(?=\d{2}\b)", ",", normalized)
        return self._amounts(normalized)

    def _extract_bami(self, rows: list[NormalizedOcrRow]) -> StatementControlTotals:
        opening_balance: Decimal | None = None
        closing_balance: Decimal | None = None
        for row in rows:
            compact = _compact(row.text)
            amounts = self._amounts(row.text)
            if not amounts:
                continue
            if "ANCIENSOLDEAU" in compact:
                opening_balance = amounts[-1]
            elif "NOUVEAUSOLDEAU" in compact:
                closing_balance = amounts[-1]
        return StatementControlTotals(
            opening_balance=opening_balance,
            closing_balance=closing_balance,
            opening_balance_side="credit" if opening_balance is not None else None,
            closing_balance_side="credit" if closing_balance is not None else None,
            source="bami_balances",
            validation_required=opening_balance is not None and closing_balance is not None,
        )

    def _extract_lcl(self, rows: list[NormalizedOcrRow]) -> StatementControlTotals:
        opening_balance: Decimal | None = None
        opening_balance_sum = Decimal("0.00")
        debit_total_sum = Decimal("0.00")
        credit_total_sum = Decimal("0.00")
        totals_found = 0
        seen_totals: set[tuple[int, Decimal, Decimal]] = set()
        ordered_rows = sorted(rows, key=lambda row: (row.page, row.row_index))

        for index, row in enumerate(ordered_rows):
            compact = _compact(row.text)
            if "ANCIENSOLDE" in compact:
                amounts = self._amounts(row.text)
                opening_balance = amounts[0] if amounts else self._next_amount(ordered_rows, index)
                continue

            if compact == "TOTAUX" or compact.startswith("TOTAUX"):
                amounts = self._amounts(row.text)
                for following in ordered_rows[index + 1 : index + 5]:
                    amounts.extend(self._amounts(following.text))
                    if len(amounts) >= 2:
                        break
                if len(amounts) >= 2:
                    raw_debit_total = amounts[0]
                    raw_credit_total = amounts[1]
                    adjusted_debit_total = raw_debit_total
                    if opening_balance is not None:
                        adjusted_debit_total = (adjusted_debit_total - opening_balance).quantize(Decimal("0.01"))
                    total_key = (row.page, adjusted_debit_total, raw_credit_total)
                    if total_key not in seen_totals:
                        debit_total_sum += adjusted_debit_total
                        credit_total_sum += raw_credit_total
                        if opening_balance is not None:
                            opening_balance_sum += opening_balance
                        seen_totals.add(total_key)
                        totals_found += 1
                    opening_balance = None
                continue

        return StatementControlTotals(
            debit_total=debit_total_sum.quantize(Decimal("0.01")) if totals_found else None,
            credit_total=credit_total_sum.quantize(Decimal("0.01")) if totals_found else None,
            opening_balance=opening_balance_sum.quantize(Decimal("0.01")) if opening_balance_sum else opening_balance,
            opening_balance_side="credit" if opening_balance_sum or opening_balance is not None else None,
            source="lcl_totals",
            validation_required=totals_found > 0,
        )

    def _extract_credit_agricole(self, rows: list[NormalizedOcrRow]) -> StatementControlTotals:
        debit_total = Decimal("0.00")
        credit_total = Decimal("0.00")
        total_rows = 0
        has_partial_total = False

        for row in rows:
            compact = _compact(row.text)
            if "TOTALDESOPERATIONS" not in compact:
                continue
            totals = self._credit_agricole_total_amounts(row)
            if totals is None:
                continue
            debit_amount, credit_amount = totals
            if debit_amount == Decimal("0.00") or credit_amount == Decimal("0.00"):
                has_partial_total = True

            # Credit Agricole PDFs can bundle several bank statements in one
            # file. Each section exposes PDF Debit/Credit movement totals; the
            # public parsed statement uses the same operation-side convention.
            debit_total += debit_amount
            credit_total += credit_amount
            total_rows += 1

        if total_rows == 0:
            return StatementControlTotals()

        return StatementControlTotals(
            debit_total=debit_total.quantize(Decimal("0.01")),
            credit_total=credit_total.quantize(Decimal("0.01")),
            source="credit_agricole_total_des_operations_unreliable"
            if has_partial_total
            else "credit_agricole_total_des_operations",
            validation_required=not has_partial_total,
        )

    def _extract_pouyanne(self, rows: list[NormalizedOcrRow]) -> StatementControlTotals:
        ordered_rows = sorted(rows, key=lambda row: (row.page, row.row_index))
        table_totals: list[tuple[int, tuple[Decimal, Decimal]]] = []
        rec_text_totals: list[tuple[int, tuple[Decimal, Decimal]]] = []

        for index, row in enumerate(ordered_rows):
            compact = _compact(row.text)
            if "TOTAUXDESMOUVEMENTS" not in compact:
                continue
            totals = self._pouyanne_total_amounts(ordered_rows, index)
            if totals is None:
                continue
            if row.source_kind == "table_html" and len(self._pouyanne_direct_amounts(row)) >= 2:
                table_totals.append((row.page, totals))
            elif row.source_kind == "rec_text":
                rec_text_totals.append((row.page, totals))

        movement_totals: list[tuple[Decimal, Decimal]] = []
        if table_totals:
            for _, totals in table_totals:
                if not movement_totals or movement_totals[-1] != totals:
                    movement_totals.append(totals)
            last_table_page = max(page for page, _ in table_totals)
            trailing_rec_text_totals = [
                totals
                for page, totals in rec_text_totals
                if page > last_table_page
            ]
            if trailing_rec_text_totals:
                movement_totals.append(
                    max(trailing_rec_text_totals, key=lambda totals: totals[0] + totals[1])
                )
        elif rec_text_totals:
            for _, totals in rec_text_totals:
                if not movement_totals or movement_totals[-1] != totals:
                    movement_totals.append(totals)

        if not movement_totals:
            return StatementControlTotals()

        movement_totals = self._drop_cumulative_total_misreads(movement_totals)

        statement_totals: list[tuple[Decimal, Decimal]] = []
        current_debit, current_credit = movement_totals[0]
        for debit_amount, credit_amount in movement_totals[1:]:
            if debit_amount < current_debit or credit_amount < current_credit:
                statement_totals.append((current_debit, current_credit))
            current_debit = debit_amount
            current_credit = credit_amount
        statement_totals.append((current_debit, current_credit))

        debit_total = sum((debit for debit, _ in statement_totals), Decimal("0.00"))
        credit_total = sum((credit for _, credit in statement_totals), Decimal("0.00"))

        return StatementControlTotals(
            debit_total=debit_total.quantize(Decimal("0.01")),
            credit_total=credit_total.quantize(Decimal("0.01")),
            source="pouyanne_movement_totals",
            validation_required=True,
        )

    @staticmethod
    def _drop_cumulative_total_misreads(
        movement_totals: list[tuple[Decimal, Decimal]],
    ) -> list[tuple[Decimal, Decimal]]:
        # Per-page "TOTAUX DES MOUVEMENTS" are cumulative within one statement,
        # so the series only decreases at a statement boundary. A single dip that
        # the very next reading climbs back over (>= the pre-dip totals on both
        # sides) cannot be a boundary — a new statement cannot exceed the whole
        # previous statement in one page — so it is an OCR misread to discard.
        filtered: list[tuple[Decimal, Decimal]] = []
        for index, totals in enumerate(movement_totals):
            if filtered and index + 1 < len(movement_totals):
                previous = filtered[-1]
                following = movement_totals[index + 1]
                dips = totals[0] < previous[0] or totals[1] < previous[1]
                resumes = following[0] >= previous[0] and following[1] >= previous[1]
                if dips and resumes:
                    continue
            filtered.append(totals)
        return filtered

    def _extract_qonto(self, rows: list[NormalizedOcrRow]) -> StatementControlTotals:
        debit_total = Decimal("0.00")
        credit_total = Decimal("0.00")
        movement_total_rows = 0
        balances: list[tuple[Decimal, str | None]] = []

        ordered_rows = sorted(rows, key=lambda row: (row.page, row.row_index))
        for index, row in enumerate(ordered_rows):
            compact = _compact(row.text)
            amounts = self._qonto_amounts(row.text)

            if "ENTREES" in compact:
                if not amounts:
                    amounts = self._next_qonto_amounts(ordered_rows, index)
                if not amounts:
                    continue
                credit_total += amounts[-1]
                movement_total_rows += 1
                continue
            if "SORTIES" in compact:
                if not amounts:
                    amounts = self._next_qonto_amounts(ordered_rows, index)
                if not amounts:
                    continue
                debit_total += amounts[-1]
                movement_total_rows += 1
                continue
            if compact.startswith("SOLDEAU"):
                amount_source = row.text
                if not amounts:
                    next_amount_row = self._next_qonto_amount_row(ordered_rows, index)
                    if next_amount_row is not None:
                        amount_source = next_amount_row.text
                        amounts = self._qonto_amounts(next_amount_row.text)
                if not amounts:
                    continue
                signed, side = self._qonto_signed_balance_from_row(amount_source, amounts[-1])
                if signed is not None:
                    if side is None:
                        side = "credit" if signed >= 0 else "debit"
                    balances.append((signed, side))

        opening_balance: Decimal | None = None
        closing_balance: Decimal | None = None
        opening_balance_side: str | None = None
        closing_balance_side: str | None = None
        if len(balances) >= 2:
            opening_balance, opening_balance_side = balances[0]
            closing_balance, closing_balance_side = balances[-1]

        movement_reliable = movement_total_rows >= 2
        balance_reliable = (
            opening_balance is not None
            and closing_balance is not None
            and opening_balance_side is not None
            and closing_balance_side is not None
        )
        return StatementControlTotals(
            debit_total=debit_total.quantize(Decimal("0.01")) if movement_reliable else None,
            credit_total=credit_total.quantize(Decimal("0.01")) if movement_reliable else None,
            opening_balance=opening_balance,
            closing_balance=closing_balance,
            opening_balance_side=opening_balance_side,
            closing_balance_side=closing_balance_side,
            source="qonto_summary",
            validation_required=movement_reliable or balance_reliable,
        )

    def _extract_societe_generale(self, rows: list[NormalizedOcrRow]) -> StatementControlTotals:
        ordered_rows = sorted(rows, key=lambda row: (row.page, row.row_index))
        table_totals: list[tuple[int, int, tuple[Decimal, Decimal]]] = []
        rec_text_totals: list[tuple[int, int, tuple[Decimal, Decimal]]] = []
        opening_balances: list[tuple[int, int, Decimal, str | None]] = []
        closing_balances: list[tuple[int, int, Decimal, str | None]] = []

        for index, row in enumerate(ordered_rows):
            compact = _compact(row.text)
            amounts = self._amounts(row.text)
            if not amounts and row.cells:
                amounts = [
                    amount
                    for cell in row.cells
                    for amount in self._amounts(cell)
                ]

            if "TOTAUXDESMOUVEMENTS" in compact:
                totals = self._societe_generale_total_amounts(row)
                if totals is None:
                    totals = self._societe_generale_following_total_amounts(ordered_rows, index)
                if totals is None:
                    continue
                target = table_totals if row.source_kind == "table_html" else rec_text_totals
                target.append((row.page, row.row_index, totals))
                continue

            if self._is_opening_balance_label(compact) and amounts:
                signed, side = self._signed_balance_from_row(row.text, amounts[-1])
                if signed is not None:
                    opening_balances.append((row.page, row.row_index, signed, side))
                continue

            if self._is_closing_balance_label(compact) and amounts:
                signed, side = self._signed_balance_from_row(row.text, amounts[-1])
                if signed is not None:
                    closing_balances.append((row.page, row.row_index, signed, side))

        selected_totals = [*table_totals, *rec_text_totals]
        debit_total: Decimal | None = None
        credit_total: Decimal | None = None
        if selected_totals:
            best_by_page: dict[int, tuple[int, tuple[Decimal, Decimal]]] = {}
            for page, _, totals in selected_totals:
                debit_amount, credit_amount = totals
                current = best_by_page.get(page)
                if current is None or debit_amount + credit_amount > current[1][0] + current[1][1]:
                    best_by_page[page] = (page, totals)
            statement_totals = [
                totals
                for _, totals in sorted(best_by_page.values(), key=lambda item: item[0])
            ]
            debit_total = sum((debit for debit, _ in statement_totals), Decimal("0.00")).quantize(Decimal("0.01"))
            credit_total = sum((credit for _, credit in statement_totals), Decimal("0.00")).quantize(Decimal("0.01"))

        opening_balance: Decimal | None = None
        closing_balance: Decimal | None = None
        opening_balance_side: str | None = None
        closing_balance_side: str | None = None
        if opening_balances:
            _, _, opening_balance, opening_balance_side = sorted(opening_balances)[0]
        if closing_balances:
            _, _, closing_balance, closing_balance_side = sorted(closing_balances)[-1]

        movement_reliable = debit_total is not None and credit_total is not None
        balance_reliable = (
            opening_balance is not None
            and closing_balance is not None
            and opening_balance_side is not None
            and closing_balance_side is not None
        )
        return StatementControlTotals(
            debit_total=debit_total,
            credit_total=credit_total,
            opening_balance=opening_balance,
            closing_balance=closing_balance,
            opening_balance_side=opening_balance_side,
            closing_balance_side=closing_balance_side,
            source="societe_generale_controls",
            validation_required=movement_reliable or balance_reliable,
        )

    def _extract_ccf(self, rows: list[NormalizedOcrRow]) -> StatementControlTotals:
        ordered_rows = sorted(rows, key=lambda row: (row.page, row.row_index))
        primary_totals: dict[int, tuple[int, Decimal, Decimal]] = {}

        for index, row in enumerate(ordered_rows):
            compact = _compact(row.text)
            if "TOTALDESOPERATIONS" not in compact and "TOTALDESOPRATIONS" not in compact:
                continue

            row_amounts = self._ccf_row_amounts(row)
            if self._is_closing_balance_label(compact) and len(row_amounts) < 3:
                continue

            totals = self._ccf_totals_from_amounts(row_amounts)
            rank = 0
            if totals is None:
                window_amounts = self._ccf_following_total_amounts(ordered_rows, start_index=index)
                totals = self._ccf_totals_from_amounts(window_amounts, prefer_first=True)
                rank = 1
            if totals is None:
                continue

            debit_total, credit_total = totals
            existing = primary_totals.get(row.page)
            if existing is None or rank < existing[0]:
                primary_totals[row.page] = (rank, debit_total, credit_total)

        if not primary_totals:
            return StatementControlTotals()

        debit_total = sum((debit for _rank, debit, _credit in primary_totals.values()), Decimal("0.00"))
        credit_total = sum((credit for _rank, _debit, credit in primary_totals.values()), Decimal("0.00"))
        return StatementControlTotals(
            debit_total=debit_total.quantize(Decimal("0.01")),
            credit_total=credit_total.quantize(Decimal("0.01")),
            source="ccf_total_des_operations",
            validation_required=True,
        )

    def _next_qonto_amounts(self, rows: list[NormalizedOcrRow], start_index: int) -> list[Decimal]:
        next_amount_row = self._next_qonto_amount_row(rows, start_index)
        if next_amount_row is None:
            return []
        return self._qonto_amounts(next_amount_row.text)

    def _next_qonto_amount_row(self, rows: list[NormalizedOcrRow], start_index: int) -> NormalizedOcrRow | None:
        for following in rows[start_index + 1 : start_index + 3]:
            amounts = self._qonto_amounts(following.text)
            if amounts:
                return following
        return None

    def _qonto_signed_balance_from_row(self, text: str, amount: Decimal) -> tuple[Decimal | None, str | None]:
        normalized = _normalize_ascii(text)
        if re.search(r"[-−–]\s*" + r"(?:\d{1,3}(?:[ .\u202f]\d{3})*|\d+)(?:[,.]\d{2})", normalized):
            return -amount, "debit"
        if re.search(r"\+\s*" + r"(?:\d{1,3}(?:[ .\u202f]\d{3})*|\d+)(?:[,.]\d{2})", normalized):
            return amount, "credit"
        return self._signed_balance_from_row(text, amount)

    def _qonto_amounts(self, text: str) -> list[Decimal]:
        amounts: list[Decimal] = []
        pattern = re.compile(r"(?<![\d/.,])(?P<amount>(?:\d{1,3}(?:[ \u202f]\d{3})*|\d+)(?:[,.]\d{2}))(?![./]\d)")
        for match in pattern.finditer(_normalize_ascii(text)):
            raw_amount = match.group("amount")
            normalized = raw_amount.replace("\u202f", " ").replace(" ", "")
            if "," in normalized:
                normalized = normalized.replace(".", "").replace(",", ".")
            try:
                amounts.append(Decimal(normalized).quantize(Decimal("0.01")))
            except Exception:
                continue
        return amounts

    def _societe_generale_total_amounts(self, row: NormalizedOcrRow) -> tuple[Decimal, Decimal] | None:
        if row.cells and len(row.cells) >= 3:
            debit_candidates = self._amounts(str(row.cells[-2]))
            credit_candidates = self._amounts(str(row.cells[-1]))
            if debit_candidates or credit_candidates:
                return (
                    debit_candidates[0] if debit_candidates else Decimal("0.00"),
                    credit_candidates[0] if credit_candidates else Decimal("0.00"),
                )

        amounts = self._amounts(row.text)
        if len(amounts) < 2 and row.cells:
            amounts = [
                amount
                for cell in row.cells
                for amount in self._amounts(cell)
            ]
        if len(amounts) < 2:
            return None
        return amounts[-2], amounts[-1]

    def _societe_generale_following_total_amounts(
        self,
        ordered_rows: list[NormalizedOcrRow],
        row_index: int,
    ) -> tuple[Decimal, Decimal] | None:
        row = ordered_rows[row_index]
        collected: list[Decimal] = []
        for following in ordered_rows[row_index + 1 : row_index + 6]:
            if following.page != row.page:
                break
            compact = _compact(following.text)
            if collected and ("NOUVEAUSOLDE" in compact or "SOLDE" in compact):
                break
            collected.extend(self._amounts(following.text))
            if len(collected) >= 2:
                return collected[0], collected[1]
        return None

    def _pouyanne_total_amounts(
        self,
        ordered_rows: list[NormalizedOcrRow],
        row_index: int,
    ) -> tuple[Decimal, Decimal] | None:
        row = ordered_rows[row_index]
        amounts = self._pouyanne_direct_amounts(row)
        if len(amounts) >= 2:
            return amounts[0], amounts[1]

        same_line = self._pouyanne_same_line_amounts(ordered_rows, row)
        if same_line is not None:
            return same_line

        collected = list(amounts)
        for following in ordered_rows[row_index + 1 :]:
            if following.page != row.page:
                break
            compact = _compact(following.text)
            if self._is_pouyanne_total_footer_boundary(compact, raw_text=following.text):
                break
            if collected and ("NOUVEAUSOLDE" in compact or "SOLDE" in compact):
                break
            following_amounts = self._amounts(following.text)
            if not following_amounts:
                continue
            for amount in following_amounts:
                if collected and collected[-1] == amount:
                    continue
                collected.append(amount)
                if len(collected) >= 2:
                    return collected[0], collected[1]

        return None

    def _pouyanne_same_line_amounts(
        self,
        ordered_rows: list[NormalizedOcrRow],
        label_row: NormalizedOcrRow,
    ) -> tuple[Decimal, Decimal] | None:
        # Phone photos tilt the page, so OCR reading order interleaves tokens
        # from neighbouring printed lines: walking forward from the TOTAUX label
        # then pairs it with amounts of another line, or with nothing at all.
        # The tilt-corrected line ordinate pairs the label with the amounts
        # printed on its own line; left-to-right order keeps (debit, credit).
        if not label_row.bbox or len(label_row.bbox) != 4:
            return None
        page_rows = [
            other
            for other in ordered_rows
            if other.page == label_row.page
            and other.source_kind == "rec_text"
            and other.bbox
            and len(other.bbox) == 4
        ]
        slope = estimate_polygon_x_slope_from_rows(page_rows) or 0.0

        def line_y(row: NormalizedOcrRow) -> float:
            center_x = (float(row.bbox[0]) + float(row.bbox[2])) / 2.0
            center_y = (float(row.bbox[1]) + float(row.bbox[3])) / 2.0
            return center_y + slope * center_x

        label_y = line_y(label_row)
        label_left = float(label_row.bbox[0])
        candidates: list[tuple[float, Decimal]] = []
        for other in page_rows:
            if other is label_row:
                continue
            if abs(line_y(other) - label_y) > 18.0:
                continue
            if float(other.bbox[0]) <= label_left:
                continue
            for amount in self._amounts(other.text):
                candidates.append((float(other.bbox[0]), amount))
        if len(candidates) < 2:
            return None
        candidates.sort(key=lambda item: item[0])
        # The debit/credit totals are the two rightmost columns of the table.
        return candidates[-2][1], candidates[-1][1]

    def _is_pouyanne_total_footer_boundary(self, compact: str, *, raw_text: str = "") -> bool:
        if any(
            marker in compact
            for marker in (
                "POURUNEPLUSGRANDETRANSPARENCE",
                "CORRESPONDANTAUXFRAIS",
                "CORRESPONDANTADESFRAIS",
                "LABANQUEPOUYANNEESTDOTEE",
                "SERVICERECLAMATIONSCLIENTS",
                "SIEGESOCIAL",
                "WWWPOUYANNEFR",
            )
        ):
            return True
        # Structural fallback so a reworded legal footer still closes the
        # totals zone: totals/balance lines are short uppercase-and-digit
        # rows, while legal mentions are long lowercase sentences.
        letters = [char for char in str(raw_text) if char.isalpha()]
        if len(str(raw_text).strip()) >= 60 and letters:
            lowercase_ratio = sum(1 for char in letters if char.islower()) / len(letters)
            if lowercase_ratio >= 0.6:
                return True
        return False

    def _pouyanne_direct_amounts(self, row: NormalizedOcrRow) -> list[Decimal]:
        amounts = self._amounts(row.text)
        if len(amounts) >= 2:
            return amounts
        return [
            amount
            for cell in row.cells
            for amount in self._amounts(cell)
        ]

    def _credit_agricole_total_amounts(self, row: NormalizedOcrRow) -> tuple[Decimal, Decimal] | None:
        amounts = self._amounts(row.text)
        if len(amounts) >= 2:
            return amounts[0], amounts[1]

        if row.cells and len(row.cells) >= 5:
            debit_candidates = self._amounts(str(row.cells[3]))
            credit_candidates = self._amounts(str(row.cells[4]))
            if debit_candidates or credit_candidates:
                return (
                    debit_candidates[0] if debit_candidates else Decimal("0.00"),
                    credit_candidates[0] if credit_candidates else Decimal("0.00"),
                )

        amounts = [
            amount
            for cell in row.cells
            for amount in self._amounts(cell)
        ]
        if len(amounts) < 2:
            return None
        return amounts[0], amounts[1]

    def _merge(self, base: StatementControlTotals, override: StatementControlTotals) -> StatementControlTotals:
        source = "+".join(
            part
            for part in (base.source, override.source)
            if part
        ) or None
        return StatementControlTotals(
            debit_total=override.debit_total if override.debit_total is not None else base.debit_total,
            credit_total=override.credit_total if override.credit_total is not None else base.credit_total,
            opening_balance=override.opening_balance if override.opening_balance is not None else base.opening_balance,
            closing_balance=override.closing_balance if override.closing_balance is not None else base.closing_balance,
            opening_balance_side=override.opening_balance_side if override.opening_balance_side is not None else base.opening_balance_side,
            closing_balance_side=override.closing_balance_side if override.closing_balance_side is not None else base.closing_balance_side,
            source=source,
            validation_required=base.validation_required or override.validation_required,
        )

    def _is_opening_balance_label(self, compact: str) -> bool:
        if "ANCIENSOLDE" in compact:
            return True
        if "SOLDEPRECEDENT" in compact:
            return True
        if compact.startswith("SOLDEAU") and "NOUVEAU" not in compact:
            return True
        return False

    def _is_closing_balance_label(self, compact: str) -> bool:
        if "NOUVEAUSOLDE" in compact:
            return True
        if compact.startswith("SOLDECREDITEUR") or compact.startswith("SOLDEDEBITEUR"):
            return True
        if compact.startswith("SOLDEENEUROS"):
            return True
        return False

    def _signed_balance_from_row(self, text: str, amount: Decimal) -> tuple[Decimal | None, str | None]:
        compact = _compact(text)
        side: str | None = None
        if "DEBITEUR" in compact or "DEBIT" in compact:
            side = "debit"
        elif "CREDITEUR" in compact or "CREDIT" in compact:
            side = "credit"

        normalized = _normalize_ascii(text)
        if re.search(r"[-−–]\s*" + AMOUNT_TEXT_RE, normalized):
            side = "debit"

        if side == "debit":
            return -amount, side
        if side == "credit":
            return amount, side
        return amount, None

    def _next_amount(self, rows: list[NormalizedOcrRow], start_index: int) -> Decimal | None:
        for row in rows[start_index + 1 : start_index + 4]:
            amounts = self._amounts(row.text)
            if amounts:
                return amounts[0]
        return None

    def _amounts(self, text: str) -> list[Decimal]:
        amounts: list[Decimal] = []
        for match in AMOUNT_TOKEN_RE.finditer(_normalize_ascii(text)):
            raw_amount = match.group("amount")
            if re.fullmatch(r"\d{2}\.\d{2}", raw_amount):
                continue
            try:
                amounts.append(_parse_amount(raw_amount))
            except (InvalidOperation, ValueError):
                continue
        return amounts

    def _ccf_row_amounts(self, row: NormalizedOcrRow) -> list[Decimal]:
        amounts = self._ccf_amounts(row.text)
        if len(amounts) >= 2:
            return amounts
        cell_amounts = [
            amount
            for cell in row.cells
            for amount in self._ccf_amounts(cell)
        ]
        return cell_amounts if cell_amounts else amounts

    def _ccf_following_total_amounts(
        self,
        ordered_rows: list[NormalizedOcrRow],
        *,
        start_index: int,
    ) -> list[Decimal]:
        row = ordered_rows[start_index]
        amounts: list[Decimal] = []
        for candidate in ordered_rows[start_index + 1 : start_index + 6]:
            if candidate.page != row.page:
                break
            compact = _compact(candidate.text)
            if self._is_closing_balance_label(compact):
                break
            candidate_amounts = self._ccf_row_amounts(candidate)
            amounts.extend(candidate_amounts)
            if len(amounts) >= 2:
                break
        return amounts

    def _ccf_amounts(self, text: str) -> list[Decimal]:
        amounts: list[Decimal] = []
        for match in AMOUNT_TOKEN_RE.finditer(_normalize_ascii(text)):
            raw_amount = match.group("amount")
            if re.fullmatch(r"\d{2}\.\d{2}", raw_amount):
                continue
            amounts.append(self._parse_ccf_amount(raw_amount))
        return amounts

    def _parse_ccf_amount(self, raw: str) -> Decimal:
        normalized = str(raw).replace("\u202f", " ").replace(" ", "")
        if "," in normalized:
            normalized = normalized.replace(".", "").replace(",", ".")
        return Decimal(normalized).quantize(Decimal("0.01"))

    def _ccf_totals_from_amounts(
        self,
        amounts: list[Decimal],
        *,
        prefer_first: bool = False,
    ) -> tuple[Decimal, Decimal] | None:
        if len(amounts) < 2:
            return None
        if prefer_first or len(amounts) == 2:
            return amounts[0], amounts[1]
        return amounts[-3], amounts[-2]


class OperationSideReconciler:
    _SCORE_MARGIN = 2

    def __init__(self) -> None:
        self._side_classifier = BankStatementLabelSideClassifier()

    def reconcile(
        self,
        operations: list[ParsedBankStatementOperation],
        control_totals: StatementControlTotals,
        *,
        bank_key: str | None = None,
    ) -> list[ParsedBankStatementOperation]:
        if control_totals.debit_total is None or control_totals.credit_total is None:
            return self._reconcile_from_balances(operations, control_totals, bank_key=bank_key)

        target_debit = control_totals.debit_total.quantize(Decimal("0.01"))
        target_credit = control_totals.credit_total.quantize(Decimal("0.01"))
        actual_debit = _sum_debit(operations)
        actual_credit = _sum_credit(operations)

        debit_gap = (target_debit - actual_debit).quantize(Decimal("0.01"))
        credit_gap = (actual_credit - target_credit).quantize(Decimal("0.01"))
        if debit_gap == Decimal("0.00") and credit_gap == Decimal("0.00"):
            return operations

        if debit_gap > 0 and credit_gap == debit_gap:
            subset = self._best_subset_sum(
                [operation for operation in operations if operation.credit is not None],
                debit_gap,
                preferred_side="debit",
                bank_key=bank_key,
            )
            if subset is not None:
                for operation in subset:
                    self._flip_to_debit(operation)
            return operations

        debit_excess = (actual_debit - target_debit).quantize(Decimal("0.01"))
        credit_deficit = (target_credit - actual_credit).quantize(Decimal("0.01"))
        if debit_excess > 0 and credit_deficit == debit_excess:
            subset = self._best_subset_sum(
                [operation for operation in operations if operation.debit is not None],
                debit_excess,
                preferred_side="credit",
                bank_key=bank_key,
            )
            if subset is not None:
                for operation in subset:
                    self._flip_to_credit(operation)
        return operations

    def _reconcile_from_balances(
        self,
        operations: list[ParsedBankStatementOperation],
        control_totals: StatementControlTotals,
        *,
        bank_key: str | None,
    ) -> list[ParsedBankStatementOperation]:
        if control_totals.opening_balance is None or control_totals.closing_balance is None:
            return operations

        target_net = (control_totals.closing_balance - control_totals.opening_balance).quantize(Decimal("0.01"))
        actual_net = (_sum_credit(operations) - _sum_debit(operations)).quantize(Decimal("0.01"))
        delta = (target_net - actual_net).quantize(Decimal("0.01"))
        if delta == Decimal("0.00"):
            return operations

        half_delta = (abs(delta) / Decimal("2")).quantize(Decimal("0.01"))
        if (half_delta * Decimal("2")).quantize(Decimal("0.01")) != abs(delta):
            return operations

        if delta > 0:
            subset = self._best_subset_sum(
                [operation for operation in operations if operation.debit is not None],
                half_delta,
                preferred_side="credit",
                bank_key=bank_key,
            )
            if subset is not None:
                for operation in subset:
                    self._flip_to_credit(operation)
            return operations

        subset = self._best_subset_sum(
            [operation for operation in operations if operation.credit is not None],
            half_delta,
            preferred_side="debit",
            bank_key=bank_key,
        )
        if subset is not None:
            for operation in subset:
                self._flip_to_debit(operation)
        return operations

    def _best_subset_sum(
        self,
        operations: list[ParsedBankStatementOperation],
        target: Decimal,
        *,
        preferred_side: str,
        bank_key: str | None,
    ) -> list[ParsedBankStatementOperation] | None:
        return self._best_scored_subset_sum(
            operations,
            target,
            preferred_side=preferred_side,
            bank_key=bank_key,
        )

    def _best_scored_subset_sum(
        self,
        operations: list[ParsedBankStatementOperation],
        target: Decimal,
        *,
        preferred_side: str,
        bank_key: str | None,
    ) -> list[ParsedBankStatementOperation] | None:
        target_cents = _decimal_cents(target)
        if target_cents <= 0:
            return []
        if len(operations) > 80:
            return None

        states: dict[int, tuple[int, list[ParsedBankStatementOperation], int, int | None]] = {0: (0, [], 1, None)}
        for operation in operations:
            amount = operation.debit or operation.credit
            if amount is None:
                continue
            amount_cents = _decimal_cents(amount)
            if amount_cents <= 0 or amount_cents > target_cents:
                continue

            operation_score = self._operation_side_score(
                operation,
                preferred_side=preferred_side,
                bank_key=bank_key,
            )
            for current_sum, state in list(states.items()):
                next_sum = current_sum + amount_cents
                if next_sum > target_cents:
                    continue
                current_score, current_subset, tie_count, second_score = state
                next_state = (
                    current_score + operation_score,
                    [*current_subset, operation],
                    tie_count,
                    second_score + operation_score if second_score is not None else None,
                )
                states[next_sum] = self._merge_scored_subset_state(states.get(next_sum), next_state)
                if len(states) > 5000:
                    return None

        result = states.get(target_cents)
        if result is None:
            return None
        best_score, best_subset, tie_count, second_score = result
        if tie_count > 1:
            return None
        if second_score is not None and best_score - second_score < self._SCORE_MARGIN:
            return None
        return best_subset

    def _operation_side_score(
        self,
        operation: ParsedBankStatementOperation,
        *,
        preferred_side: str,
        bank_key: str | None,
    ) -> int:
        hint = self._side_classifier.infer_hint(operation.label, bank_key=bank_key)
        other_side = "credit" if preferred_side == "debit" else "debit"
        return hint.score_for(preferred_side) - hint.score_for(other_side)

    def _merge_scored_subset_state(
        self,
        existing: tuple[int, list[ParsedBankStatementOperation], int, int | None] | None,
        candidate: tuple[int, list[ParsedBankStatementOperation], int, int | None],
    ) -> tuple[int, list[ParsedBankStatementOperation], int, int | None]:
        if existing is None:
            return candidate

        best_score, best_subset, tie_count, second_score = existing
        candidate_score, candidate_subset, candidate_tie_count, candidate_second_score = candidate

        if candidate_score > best_score:
            next_second = best_score
            if candidate_second_score is not None:
                next_second = max(next_second, candidate_second_score)
            return candidate_score, candidate_subset, candidate_tie_count, next_second
        if candidate_score == best_score:
            next_second = second_score
            if candidate_second_score is not None:
                next_second = candidate_second_score if next_second is None else max(next_second, candidate_second_score)
            return best_score, best_subset, tie_count + candidate_tie_count, next_second
        if second_score is None or candidate_score > second_score:
            return best_score, best_subset, tie_count, candidate_score
        return existing

    def _subset_sum(
        self,
        operations: list[ParsedBankStatementOperation],
        target: Decimal,
    ) -> list[ParsedBankStatementOperation] | None:
        return self._unique_subset_sum(operations, target)

    def _unique_subset_sum(
        self,
        operations: list[ParsedBankStatementOperation],
        target: Decimal,
    ) -> list[ParsedBankStatementOperation] | None:
        target_cents = _decimal_cents(target)
        if target_cents <= 0:
            return []
        if len(operations) > 80:
            return None

        sums: dict[int, list[ParsedBankStatementOperation] | None] = {0: []}
        for operation in operations:
            amount = operation.debit or operation.credit
            if amount is None:
                continue
            amount_cents = _decimal_cents(amount)
            if amount_cents <= 0 or amount_cents > target_cents:
                continue
            for current_sum, subset in list(sums.items()):
                if subset is None:
                    continue
                next_sum = current_sum + amount_cents
                if next_sum > target_cents:
                    continue
                next_subset = [*subset, operation]
                if next_sum in sums:
                    sums[next_sum] = None
                else:
                    sums[next_sum] = next_subset
                if len(sums) > 5000:
                    return None

        result = sums.get(target_cents)
        return result if isinstance(result, list) else None

    def _flip_to_debit(self, operation: ParsedBankStatementOperation) -> None:
        amount = operation.credit
        if amount is None:
            return
        operation.credit = None
        operation.debit = amount
        operation.signed_amount = -amount

    def _flip_to_credit(self, operation: ParsedBankStatementOperation) -> None:
        amount = operation.debit
        if amount is None:
            return
        operation.debit = None
        operation.credit = amount
        operation.signed_amount = amount


def _sum_debit(operations: list[ParsedBankStatementOperation]) -> Decimal:
    return sum(
        (operation.debit or Decimal("0.00") for operation in operations),
        Decimal("0.00"),
    ).quantize(Decimal("0.01"))


def _sum_credit(operations: list[ParsedBankStatementOperation]) -> Decimal:
    return sum(
        (operation.credit or Decimal("0.00") for operation in operations),
        Decimal("0.00"),
    ).quantize(Decimal("0.01"))


def _decimal_cents(value: Decimal) -> int:
    return int((value.quantize(Decimal("0.01")) * 100).to_integral_value())


def _parse_amount(raw: str) -> Decimal:
    normalized = str(raw).replace("\u202f", " ").replace(" ", "")
    normalized = normalized.replace(".", "").replace(",", ".")
    return Decimal(normalized).quantize(Decimal("0.01"))


def _compact(text: str) -> str:
    normalized = _normalize_ascii(text).upper()
    return re.sub(r"[^A-Z0-9]", "", normalized)


def _normalize_ascii(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", fold_unicode_dashes(text))
    normalized = normalized.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", normalized).strip()
