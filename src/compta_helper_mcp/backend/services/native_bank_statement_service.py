# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pdfplumber

from compta_helper_mcp.backend.services.bank_statement_native_parsing.registry import (
    NativeBankParserSpec,
    build_native_bank_registry,
)
from compta_helper_mcp.backend.services.bank_statement_parsing.models import (
    NormalizedOcrRow,
    ParsedBankStatement,
    ParsedBankStatementOperation,
    ParsedBankStatementSection,
    ParsedBankStatementTotals,
)
from compta_helper_mcp.backend.services.bank_statement_parsing.reconciliation import (
    OperationSideReconciler,
    StatementControlTotalExtractor,
    StatementControlTotals,
)


class NativeBankStatementService:
    def __init__(
        self,
        *,
        bank_account: str = "512000",
        counterparty_account: str = "471000",
        specs: list[NativeBankParserSpec] | None = None,
    ) -> None:
        self.bank_account = bank_account
        self.counterparty_account = counterparty_account
        self.specs = specs or build_native_bank_registry()
        self.specs_by_key = {spec.key: spec for spec in self.specs}
        self._side_reconciler = OperationSideReconciler()
        self._control_total_extractor = StatementControlTotalExtractor()

    def parse_pdf(
        self,
        *,
        document_id: UUID,
        pdf_path: Path,
        detected_bank_key: str,
    ) -> ParsedBankStatement:
        statement, _ = self._parse_statement(
            document_id=document_id,
            pdf_path=pdf_path,
            detected_bank_key=detected_bank_key,
        )
        return statement

    def parse_pdf_sources(
        self,
        *,
        document_id: UUID,
        source_pdf_paths: Sequence[Path],
        detected_bank_key: str,
    ) -> ParsedBankStatement:
        """Read the files of a multi-file upload one by one, as one document.

        Each file is a statement of its own, with its own header and printed
        totals: read as a single PDF, the second header lands among the
        operations and one statement's totals get checked against the
        movements of all of them. Each file is therefore parsed and checked
        exactly as it would be alone, then the reads are laid end to end, with
        page numbers counted across the whole merged document and one control
        section per file. Any file that does not parse fails the whole read,
        like a single file would.
        """
        if not source_pdf_paths:
            raise ValueError("No source PDF to parse")

        statements: list[ParsedBankStatement] = []
        sections: list[ParsedBankStatementSection] = []
        page_offset = 0
        for index, source_pdf_path in enumerate(source_pdf_paths, start=1):
            statement, control_totals = self._parse_statement(
                document_id=document_id,
                pdf_path=source_pdf_path,
                detected_bank_key=detected_bank_key,
                page_offset=page_offset,
            )
            page_count = self._page_count(source_pdf_path)
            sections.append(
                self._build_section(
                    index=index,
                    statement=statement,
                    control_totals=control_totals,
                    source_pages=list(range(page_offset + 1, page_offset + page_count + 1)),
                )
            )
            statements.append(statement)
            page_offset += page_count

        operations = [operation for statement in statements for operation in statement.operations]
        for index, operation in enumerate(operations, start=1):
            operation.index = index

        review_reasons: list[str] = []
        for statement in statements:
            for reason in statement.review_reasons:
                if reason not in review_reasons:
                    review_reasons.append(reason)

        start_dates = [statement.statement_start_date for statement in statements if statement.statement_start_date]
        end_dates = [statement.statement_end_date for statement in statements if statement.statement_end_date]
        first = statements[0]
        return ParsedBankStatement(
            document_id=document_id,
            parser_key=first.parser_key,
            parser_version=first.parser_version,
            detected_bank_key=detected_bank_key,
            currency=first.currency,
            statement_start_date=min(start_dates) if start_dates else None,
            statement_end_date=max(end_dates) if end_dates else None,
            operation_count=len(operations),
            totals=ParsedBankStatementTotals(
                debit=sum((statement.totals.debit for statement in statements), Decimal("0.00")),
                credit=sum((statement.totals.credit for statement in statements), Decimal("0.00")),
            ),
            operations=operations,
            needs_review=bool(review_reasons),
            review_reasons=review_reasons,
            is_empty=all(statement.is_empty for statement in statements),
            statement_sections=sections,
        )

    def _parse_statement(
        self,
        *,
        document_id: UUID,
        pdf_path: Path,
        detected_bank_key: str,
        page_offset: int = 0,
    ) -> tuple[ParsedBankStatement, StatementControlTotals]:
        spec = self.specs_by_key.get(detected_bank_key)
        if spec is None:
            raise ValueError(f"Unsupported native bank parser: {detected_bank_key}")

        parser = spec.parser_cls(
            default_gl_account=self.bank_account,
            counterparty_account=self.counterparty_account,
        )
        dataframe = parser.parse_pdf(str(pdf_path))
        parser_version = str(getattr(parser, "parser_version", "1.0"))
        # Read once the parser has run: some parsers only know the printed
        # totals after walking the pages.
        control_totals = self._resolve_control_totals(
            parser=parser,
            pdf_path=pdf_path,
            bank_key=detected_bank_key,
        )
        if dataframe.empty:
            empty_statement = self._build_empty_statement_if_proven(
                document_id=document_id,
                control_totals=control_totals,
                detected_bank_key=detected_bank_key,
                parser_version=parser_version,
            )
            if empty_statement is not None:
                return empty_statement, control_totals
            raise ValueError(f"Native parser produced no rows for {detected_bank_key}")

        bank_rows = dataframe[dataframe["compte"].astype(str) == str(self.bank_account)].copy()
        if bank_rows.empty:
            empty_statement = self._build_empty_statement_if_proven(
                document_id=document_id,
                control_totals=control_totals,
                detected_bank_key=detected_bank_key,
                parser_version=parser_version,
            )
            if empty_statement is not None:
                return empty_statement, control_totals
            raise ValueError(f"Native parser produced no bank rows for {detected_bank_key}")

        bank_rows["piece_num"] = bank_rows["piece"].astype(str).str.extract(r"(\d+)", expand=False).astype(float)
        bank_rows = bank_rows.sort_values(["piece_num"], kind="stable").reset_index(drop=True)

        operations: list[ParsedBankStatementOperation] = []
        total_debit = Decimal("0.00")
        total_credit = Decimal("0.00")
        statement_start_date: date | None = None
        statement_end_date: date | None = None

        for index, row in enumerate(bank_rows.itertuples(index=False), start=1):
            operation_date = self._parse_export_date(getattr(row, "Date"))
            if operation_date is None:
                raise ValueError(f"Unable to parse export date `{getattr(row, 'Date')}` for {detected_bank_key}")

            bank_debit = Decimal(str(getattr(row, "debit", 0.0) or 0.0)).quantize(Decimal("0.01"))
            bank_credit = Decimal(str(getattr(row, "credit", 0.0) or 0.0)).quantize(Decimal("0.01"))

            statement_debit = bank_credit if bank_credit > 0 else None
            statement_credit = bank_debit if bank_debit > 0 else None
            signed_amount = (statement_credit or Decimal("0.00")) - (statement_debit or Decimal("0.00"))
            label = str(getattr(row, "libelle", "") or "").strip() or "Unknown transaction"
            source_page = self._parse_source_page(getattr(row, "source_page", 1)) + page_offset

            if statement_debit is not None:
                total_debit += statement_debit
            if statement_credit is not None:
                total_credit += statement_credit

            statement_start_date = operation_date if statement_start_date is None else min(statement_start_date, operation_date)
            statement_end_date = operation_date if statement_end_date is None else max(statement_end_date, operation_date)

            operations.append(
                ParsedBankStatementOperation(
                    index=index,
                    operation_date=operation_date,
                    booking_date=None,
                    label=label,
                    debit=statement_debit,
                    credit=statement_credit,
                    signed_amount=signed_amount,
                    currency="EUR",
                    source_page=source_page,
                    raw_row_text=(
                        f"piece={getattr(row, 'piece', '')} "
                        f"date={getattr(row, 'Date', '')} "
                        f"page={source_page} label={label} debit={bank_debit} credit={bank_credit}"
                    ),
                )
            )

        operations = self._reconcile_operations(
            operations=operations,
            control_totals=control_totals,
            bank_key=detected_bank_key,
        )
        for index, operation in enumerate(operations, start=1):
            operation.index = index

        total_debit = sum((operation.debit or Decimal("0.00") for operation in operations), Decimal("0.00")).quantize(Decimal("0.01"))
        total_credit = sum((operation.credit or Decimal("0.00") for operation in operations), Decimal("0.00")).quantize(Decimal("0.01"))
        dates = [operation.operation_date for operation in operations]
        statement_start_date = min(dates) if dates else None
        statement_end_date = max(dates) if dates else None

        statement = ParsedBankStatement(
            document_id=document_id,
            parser_key=f"{detected_bank_key}_native_bank_statement_parser",
            parser_version=parser_version,
            detected_bank_key=detected_bank_key,
            currency="EUR",
            statement_start_date=statement_start_date,
            statement_end_date=statement_end_date,
            operation_count=len(operations),
            totals=ParsedBankStatementTotals(debit=total_debit, credit=total_credit),
            operations=operations,
        )
        return statement, control_totals

    def is_supported(self, bank_key: str | None) -> bool:
        return bool(bank_key) and bank_key in self.specs_by_key

    def _build_section(
        self,
        *,
        index: int,
        statement: ParsedBankStatement,
        control_totals: StatementControlTotals,
        source_pages: list[int],
    ) -> ParsedBankStatementSection:
        # Printed figures are shown only once the read was checked against
        # them. Unchecked ones can come from a line the extractor only half
        # recognised, and a control card must not present a guess as what
        # the bank printed.
        checked = control_totals.validation_required
        return ParsedBankStatementSection(
            index=index,
            source_pages=source_pages,
            period_start=statement.statement_start_date,
            period_end=statement.statement_end_date,
            opening_balance=control_totals.opening_balance if checked else None,
            closing_balance=control_totals.closing_balance if checked else None,
            printed_debit_total=control_totals.debit_total if checked else None,
            printed_credit_total=control_totals.credit_total if checked else None,
            computed_debit_total=statement.totals.debit,
            computed_credit_total=statement.totals.credit,
            operation_count=statement.operation_count,
            review_reasons=list(statement.review_reasons),
        )

    def _page_count(self, pdf_path: Path) -> int:
        with pdfplumber.open(str(pdf_path)) as pdf:
            return len(pdf.pages)

    def _build_empty_statement_if_proven(
        self,
        *,
        document_id: UUID,
        control_totals: StatementControlTotals,
        detected_bank_key: str,
        parser_version: str,
    ) -> ParsedBankStatement | None:
        if not self._control_totals_prove_empty(control_totals):
            return None
        return ParsedBankStatement(
            document_id=document_id,
            parser_key=f"{detected_bank_key}_native_bank_statement_parser",
            parser_version=parser_version,
            detected_bank_key=detected_bank_key,
            currency="EUR",
            statement_start_date=None,
            statement_end_date=None,
            operation_count=0,
            totals=ParsedBankStatementTotals(debit=Decimal("0.00"), credit=Decimal("0.00")),
            operations=[],
            is_empty=True,
        )

    def _control_totals_prove_empty(self, control_totals: StatementControlTotals) -> bool:
        zero = Decimal("0.00")
        if control_totals.debit_total is not None or control_totals.credit_total is not None:
            return (control_totals.debit_total or zero) == zero and (control_totals.credit_total or zero) == zero
        if control_totals.opening_balance is not None and control_totals.closing_balance is not None:
            return control_totals.opening_balance == control_totals.closing_balance
        return False

    def _reconcile_operations(
        self,
        *,
        operations: list[ParsedBankStatementOperation],
        control_totals: StatementControlTotals,
        bank_key: str,
    ) -> list[ParsedBankStatementOperation]:
        if not self._has_control_totals(control_totals):
            return operations
        reconciled = self._side_reconciler.reconcile(
            operations,
            control_totals,
            bank_key=bank_key,
        )
        if control_totals.validation_required:
            self._validate_control_totals(reconciled, control_totals, bank_key=bank_key)
        return reconciled

    def _resolve_control_totals(
        self,
        *,
        parser: object,
        pdf_path: Path,
        bank_key: str,
    ) -> StatementControlTotals:
        parser_totals = getattr(parser, "native_control_totals", None)
        if not isinstance(parser_totals, StatementControlTotals):
            parser_totals = StatementControlTotals()

        extracted_totals = self._extract_control_totals_from_pdf(pdf_path=pdf_path, bank_key=bank_key)
        return self._merge_control_totals(parser_totals, extracted_totals)

    def _extract_control_totals_from_pdf(
        self,
        *,
        pdf_path: Path,
        bank_key: str,
    ) -> StatementControlTotals:
        if not pdf_path.exists():
            return StatementControlTotals()

        try:
            import pdfplumber

            lines: list[str] = []
            with pdfplumber.open(str(pdf_path)) as pdf:
                for page in pdf.pages:
                    text = page.extract_text() or ""
                    lines.extend(line for line in text.splitlines() if line.strip())
        except Exception:
            return StatementControlTotals()

        rows = [
            NormalizedOcrRow(
                page=1,
                row_index=index,
                source_kind="native_text",
                text=line,
                cells=[line],
            )
            for index, line in enumerate(lines)
        ]
        return self._control_total_extractor.extract(bank_key=bank_key, rows=rows)

    def _merge_control_totals(
        self,
        primary: StatementControlTotals,
        fallback: StatementControlTotals,
    ) -> StatementControlTotals:
        source = "+".join(part for part in (primary.source, fallback.source) if part) or None
        return StatementControlTotals(
            debit_total=primary.debit_total if primary.debit_total is not None else fallback.debit_total,
            credit_total=primary.credit_total if primary.credit_total is not None else fallback.credit_total,
            opening_balance=primary.opening_balance if primary.opening_balance is not None else fallback.opening_balance,
            closing_balance=primary.closing_balance if primary.closing_balance is not None else fallback.closing_balance,
            opening_balance_side=primary.opening_balance_side if primary.opening_balance_side is not None else fallback.opening_balance_side,
            closing_balance_side=primary.closing_balance_side if primary.closing_balance_side is not None else fallback.closing_balance_side,
            source=source,
            validation_required=primary.validation_required or fallback.validation_required,
        )

    def _has_control_totals(self, control_totals: StatementControlTotals) -> bool:
        return any(
            value is not None
            for value in (
                control_totals.debit_total,
                control_totals.credit_total,
                control_totals.opening_balance,
                control_totals.closing_balance,
            )
        )

    def _validate_control_totals(
        self,
        operations: list[ParsedBankStatementOperation],
        control_totals: StatementControlTotals,
        *,
        bank_key: str,
    ) -> None:
        actual_debit = sum((operation.debit or Decimal("0.00") for operation in operations), Decimal("0.00")).quantize(Decimal("0.01"))
        actual_credit = sum((operation.credit or Decimal("0.00") for operation in operations), Decimal("0.00")).quantize(Decimal("0.01"))

        if control_totals.debit_total is not None and control_totals.credit_total is not None:
            target_debit = control_totals.debit_total.quantize(Decimal("0.01"))
            target_credit = control_totals.credit_total.quantize(Decimal("0.01"))
            if actual_debit != target_debit or actual_credit != target_credit:
                debit_gap = (target_debit - actual_debit).quantize(Decimal("0.01"))
                credit_gap = (target_credit - actual_credit).quantize(Decimal("0.01"))
                raise ValueError(
                    f"Native parser control totals mismatch for {bank_key}: "
                    f"debit_gap={debit_gap} credit_gap={credit_gap}"
                )
            return

        if control_totals.opening_balance is not None and control_totals.closing_balance is not None:
            target_net = (control_totals.closing_balance - control_totals.opening_balance).quantize(Decimal("0.01"))
            actual_net = (actual_credit - actual_debit).quantize(Decimal("0.01"))
            if actual_net != target_net:
                net_gap = (target_net - actual_net).quantize(Decimal("0.01"))
                raise ValueError(
                    f"Native parser balance mismatch for {bank_key}: net_gap={net_gap}"
                )

    def _parse_export_date(self, raw_value: object) -> date | None:
        if raw_value is None:
            return None
        if isinstance(raw_value, datetime):
            return raw_value.date()
        if isinstance(raw_value, date):
            return raw_value

        raw = str(raw_value).strip()
        for fmt in ("%d/%m/%y", "%d/%m/%Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(raw, fmt).date()
            except ValueError:
                continue
        return None

    def _parse_source_page(self, raw_value: object) -> int:
        try:
            page = int(float(str(raw_value).strip()))
        except (TypeError, ValueError):
            return 1
        return page if page > 0 else 1
