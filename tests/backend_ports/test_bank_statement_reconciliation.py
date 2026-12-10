from __future__ import annotations

from datetime import date
from decimal import Decimal

from compta_helper_mcp.backend.services.bank_statement_parsing.models import (
    NormalizedOcrRow,
    ParsedBankStatementOperation,
)
from compta_helper_mcp.backend.services.bank_statement_parsing.reconciliation import (
    BankStatementLabelSideClassifier,
    OperationSideReconciler,
    StatementControlTotalExtractor,
    StatementControlTotals,
)


def test_label_side_classifier_uses_common_credit_and_debit_terms() -> None:
    classifier = BankStatementLabelSideClassifier()

    assert classifier.infer_side("Virement recu client exemple") == "credit"
    assert classifier.infer_side("Remise carte eurochq") == "credit"
    assert classifier.infer_side("PRLV SEPA fournisseur") == "debit"
    assert classifier.infer_side("Facture carte test") == "debit"
    assert classifier.infer_side("FRAIS COMPTE PRO", bank_key="bourso") == "debit"
    assert classifier.infer_side("VIR SEPA EI EXEMPLE", bank_key="bourso") == "credit"
    assert classifier.infer_side("RELEVE LCR AU 12 08 2025", bank_key="lcl") == "debit"
    assert classifier.infer_side("VIR SEPA CLIENT EXEMPLE", bank_key="lcl") == "credit"
    assert classifier.infer_side("VIR.RECU STRIPE") == "credit"
    assert classifier.infer_side("RETROCESSION INTERETS ET COMMISSIONS", bank_key="bnp") == "credit"
    assert classifier.infer_side("VIR SCT INST EMIS MOTIF SALAIRE", bank_key="bnp") == "debit"


def test_label_side_classifier_scores_refund_of_direct_debit_as_credit() -> None:
    hint = BankStatementLabelSideClassifier().infer_hint("REMBT PRLV SEPA fournisseur")

    assert hint.side == "credit"
    assert hint.confidence >= 0.8
    assert hint.score_credit > hint.score_debit
    assert hint.ambiguous is False


def test_label_side_classifier_scores_joined_refund_of_direct_debit_as_credit() -> None:
    classifier = BankStatementLabelSideClassifier()

    for label in ("RMBTPRLV", "REMBTPRLV"):
        hint = classifier.infer_hint(label, bank_key="bnp")
        assert hint.side == "credit"
        assert hint.confidence >= 0.8
        assert hint.score_credit > hint.score_debit
        assert hint.ambiguous is False


def test_label_side_classifier_keeps_periodic_direct_debit_as_debit() -> None:
    hint = BankStatementLabelSideClassifier().infer_hint(
        "PRLV SEPA SURAVENIR LIB VERSEMENT PERIODIQUE",
        bank_key="bnp",
    )

    assert hint.side == "debit"
    assert hint.score_debit > hint.score_credit


def test_label_side_classifier_understands_bnp_account_transfers() -> None:
    classifier = BankStatementLabelSideClassifier()

    assert classifier.infer_side("VIRCPTEACPTERECU REF", bank_key="bnp") == "credit"
    assert classifier.infer_side("VIRCPTEACPTE EMIS MOTIF", bank_key="bnp") == "debit"
    assert classifier.infer_side("VIR SCT INSTRECU RNF REGLEMENT FACTURE", bank_key="bnp") == "credit"
    assert classifier.infer_side("VIR SCT INST EMIS MOTIF", bank_key="bnp") == "debit"


def test_label_side_classifier_marks_unresolved_conflict_as_ambiguous() -> None:
    hint = BankStatementLabelSideClassifier().infer_hint("VERSEMENT CHEQUE fournisseur")

    assert hint.side is None
    assert hint.ambiguous is True
    assert hint.score_credit == hint.score_debit


def test_reconciler_flips_ambiguous_credit_to_debit_from_totals() -> None:
    operations = [
        _operation(index=1, credit="50.00"),
        _operation(index=2, credit="200.00"),
    ]

    reconciled = OperationSideReconciler().reconcile(
        operations,
        StatementControlTotals(debit_total=Decimal("50.00"), credit_total=Decimal("200.00")),
    )

    assert reconciled[0].debit == Decimal("50.00")
    assert reconciled[0].credit is None
    assert reconciled[1].credit == Decimal("200.00")


def test_reconciler_keeps_operations_when_totals_are_not_solvable() -> None:
    operations = [
        _operation(index=1, credit="50.00"),
        _operation(index=2, credit="200.00"),
    ]

    reconciled = OperationSideReconciler().reconcile(
        operations,
        StatementControlTotals(debit_total=Decimal("40.00"), credit_total=Decimal("210.00")),
    )

    assert reconciled[0].credit == Decimal("50.00")
    assert reconciled[1].credit == Decimal("200.00")


def test_reconciler_keeps_operations_when_subset_is_ambiguous() -> None:
    operations = [
        _operation(index=1, credit="50.00"),
        _operation(index=2, credit="50.00"),
        _operation(index=3, credit="200.00"),
    ]

    reconciled = OperationSideReconciler().reconcile(
        operations,
        StatementControlTotals(debit_total=Decimal("50.00"), credit_total=Decimal("250.00")),
    )

    assert [operation.credit for operation in reconciled] == [
        Decimal("50.00"),
        Decimal("50.00"),
        Decimal("200.00"),
    ]
    assert all(operation.debit is None for operation in reconciled)


def test_reconciler_chooses_subset_with_best_weighted_label_score() -> None:
    operations = [
        _operation(index=1, credit="50.00", label="PRLV SEPA fournisseur"),
        _operation(index=2, credit="50.00", label="VIREMENT RECU client"),
        _operation(index=3, credit="200.00", label="VIREMENT RECU client"),
    ]

    reconciled = OperationSideReconciler().reconcile(
        operations,
        StatementControlTotals(debit_total=Decimal("50.00"), credit_total=Decimal("250.00")),
    )

    assert reconciled[0].debit == Decimal("50.00")
    assert reconciled[0].credit is None
    assert reconciled[1].credit == Decimal("50.00")
    assert reconciled[2].credit == Decimal("200.00")


def test_reconciler_lets_unique_total_proof_override_label_hint() -> None:
    operations = [
        _operation(index=1, debit="21.50", label="PRLV SEPA fournisseur"),
        _operation(index=2, debit="200.00", label="VIREMENT RECU client"),
    ]

    reconciled = OperationSideReconciler().reconcile(
        operations,
        StatementControlTotals(debit_total=Decimal("200.00"), credit_total=Decimal("21.50")),
    )

    assert reconciled[0].credit == Decimal("21.50")
    assert reconciled[0].debit is None
    assert reconciled[1].debit == Decimal("200.00")


def test_reconciler_uses_balance_delta_when_totals_are_missing() -> None:
    operations = [_operation(index=1, debit="50.00")]

    reconciled = OperationSideReconciler().reconcile(
        operations,
        StatementControlTotals(
            opening_balance=Decimal("100.00"),
            closing_balance=Decimal("150.00"),
        ),
    )

    assert reconciled[0].credit == Decimal("50.00")
    assert reconciled[0].debit is None


def test_control_total_extractor_reads_bnp_summary_totals_before_operations() -> None:
    rows = [
        _row(index=0, text="Crédit"),
        _row(index=1, text="200,00"),
        _row(index=2, text="Débit"),
        _row(index=3, text="50,00"),
        _row(index=4, text="NATURE DES OPERATIONS"),
        _row(index=5, text="TOTAL DES OPERATIONS 999,99"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="bnp", rows=rows)

    assert totals.credit_total == Decimal("200.00")
    assert totals.debit_total == Decimal("50.00")


def test_control_total_extractor_disables_bnp_summary_for_concat_documents() -> None:
    rows = [
        _row(index=0, text="CrÃ©dit"),
        _row(index=1, text="200,00"),
        _row(index=2, text="DÃ©bit"),
        _row(index=3, text="50,00"),
        _row(index=4, text="NATURE DES OPERATIONS"),
        _row(index=5, text="CrÃ©dit"),
        _row(index=6, text="300,00"),
        _row(index=7, text="DÃ©bit"),
        _row(index=8, text="60,00"),
        _row(index=9, text="NATURE DES OPERATIONS"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="bnp", rows=rows)

    assert totals.debit_total is None
    assert totals.credit_total is None
    assert totals.validation_required is False


def test_control_total_extractor_reads_generic_total_des_operations() -> None:
    rows = [
        _row(index=0, text="TOTAL DES OPERATIONS 1 586,62 1 310,00"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="generic_bank", rows=rows)

    assert totals.debit_total == Decimal("1586.62")
    assert totals.credit_total == Decimal("1310.00")
    assert totals.validation_required is True


def test_control_total_extractor_reads_generic_totaux_des_mouvements() -> None:
    rows = [
        _row(index=0, text="TOTAUX DES MOUVEMENTS 10 051,73 4 999,56"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="pouyanne", rows=rows)

    assert totals.debit_total == Decimal("10051.73")
    assert totals.credit_total == Decimal("4999.56")
    assert totals.validation_required is True


def test_control_total_extractor_reads_cic_total_des_mouvements() -> None:
    rows = [
        _row(index=0, text="Total des mouvements 1 234,56 789,00"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="cic", rows=rows)

    assert totals.debit_total == Decimal("1234.56")
    assert totals.credit_total == Decimal("789.00")
    assert totals.validation_required is True


def test_control_total_extractor_ignores_per_side_movement_totals_for_cic() -> None:
    rows = [
        _row(index=0, text="TOTAL DES MOUVEMENTS CREDITEURS 1 234,56 789,00"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="cic", rows=rows)

    assert totals.debit_total is None
    assert totals.credit_total is None
    assert totals.validation_required is False


def test_control_total_extractor_reads_banque_postale_ccp_totals_only() -> None:
    rows = [
        _row(index=0, text="Compte Courant Postal n 12 345 67 A 890"),
        _row(index=1, text="Ancien solde au 01/01/2026 100,00"),
        _row(index=2, text="Total des oprations 1 234,56 789,00"),
        _row(index=3, text="Nouveau solde au 31/01/2026 200,00"),
        _row(index=4, text="Livret A n 123 4567890 B"),
        _row(index=5, text="Ancien solde au 01/01/2026 500,00"),
        _row(index=6, text="Total des oprations 11,11 22,22"),
        _row(index=7, text="Nouveau solde au 31/01/2026 511,11"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="banque_postal", rows=rows)

    assert totals.debit_total == Decimal("1234.56")
    assert totals.credit_total == Decimal("789.00")
    assert totals.validation_required is True


def test_control_total_extractor_ignores_savings_only_totals_for_banque_postale() -> None:
    rows = [
        _row(index=0, text="Releve de l epargne"),
        _row(index=1, text="Livret A n 123 4567890 B"),
        _row(index=2, text="Ancien solde au 01/01/2026 500,00"),
        _row(index=3, text="Total des operations 11,11 22,22"),
        _row(index=4, text="Nouveau solde au 31/01/2026 511,11"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="banque_postal", rows=rows)

    assert totals.debit_total is None
    assert totals.credit_total is None
    assert totals.validation_required is False


def test_control_total_extractor_sums_pouyanne_concat_movement_totals() -> None:
    rows = [
        _row(index=0, page=1, source_kind="table_html", text="TOTAUX DES MOUVEMENTS 10 051,73 4 999,56"),
        _row(index=1, page=2, source_kind="table_html", text="TOTAUX DES MOUVEMENTS 7 541,13 460,16"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="pouyanne", rows=rows)

    assert totals.debit_total == Decimal("17592.86")
    assert totals.credit_total == Decimal("5459.72")
    assert totals.validation_required is True


def test_control_total_extractor_sums_pouyanne_rec_text_concat_final_statement_totals() -> None:
    rows = [
        _row(index=0, page=1, text="TOTAUX DES MOUVEMENTS"),
        _row(index=1, page=1, text="454,40"),
        _row(index=2, page=2, text="REPORT DES MOUVEMENTS"),
        _row(index=3, page=2, text="454,40"),
        _row(index=4, page=2, text="70,28"),
        _row(index=5, page=6, text="TOTAUX DES MOUVEMENTS"),
        _row(index=6, page=6, text="4.999,56"),
        _row(index=7, page=6, text="10.051,73"),
        _row(index=8, page=7, text="TOTAUX DES MOUVEMENTS"),
        _row(index=9, page=7, text="759,14"),
        _row(index=10, page=7, text="225,95"),
        _row(index=11, page=13, text="TOTAUX DES MOUVEMENTS"),
        _row(index=12, page=13, text="7.541,13"),
        _row(index=13, page=13, text="460,16"),
        _row(index=14, page=14, text="TOTAUX DES MOUVEMENTS"),
        _row(index=15, page=14, text="568,39"),
        _row(index=16, page=18, text="TOTAUX DES MOUVEMENTS"),
        _row(index=17, page=18, text="6.413,80"),
        _row(index=18, page=18, text="1.934,40"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="pouyanne", rows=rows)

    assert totals.debit_total == Decimal("18954.49")
    assert totals.credit_total == Decimal("12446.29")
    assert totals.validation_required is True


def test_control_total_extractor_ignores_pouyanne_footer_number_after_partial_total() -> None:
    rows = [
        _row(index=0, page=1, text="TOTAUX DES MOUVEMENTS"),
        _row(index=1, page=1, text="568,39"),
        _row(index=2, page=1, text="(1) Pour une plus grande transparence de la tarification"),
        _row(index=3, page=1, text="Page 1"),
        _row(index=4, page=1, text="3.003"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="pouyanne", rows=rows)

    assert totals.debit_total is None
    assert totals.credit_total is None
    assert totals.validation_required is False


def test_control_total_extractor_ignores_pouyanne_reworded_legal_footer_after_partial_total() -> None:
    rows = [
        _row(index=0, page=1, text="TOTAUX DES MOUVEMENTS"),
        _row(index=1, page=1, text="568,39"),
        _row(
            index=2,
            page=1,
            text="Conformement aux dispositions en vigueur, votre etablissement met a disposition un recapitulatif annuel",
        ),
        _row(index=3, page=1, text="3.003"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="pouyanne", rows=rows)

    assert totals.debit_total is None
    assert totals.credit_total is None
    assert totals.validation_required is False


def test_control_total_extractor_ignores_pouyanne_cumulative_dip_misread() -> None:
    # Cumulative page totals only decrease at a statement boundary; a one-page
    # dip that the next page climbs back over (on both columns) is an OCR
    # misread of the totals line, not a new statement, and must not double-count.
    rows = [
        _row(index=0, page=1, text="TOTAUX DES MOUVEMENTS"),
        _row(index=1, page=1, text="1.200,00"),
        _row(index=2, page=1, text="300,00"),
        _row(index=3, page=2, text="TOTAUX DES MOUVEMENTS"),
        _row(index=4, page=2, text="7,54"),
        _row(index=5, page=2, text="360,16"),
        _row(index=6, page=3, text="TOTAUX DES MOUVEMENTS"),
        _row(index=7, page=3, text="7.541,13"),
        _row(index=8, page=3, text="460,16"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="pouyanne", rows=rows)

    assert totals.debit_total == Decimal("7541.13")
    assert totals.credit_total == Decimal("460.16")
    assert totals.validation_required is True


def test_control_total_extractor_sums_societe_generale_concat_movement_totals() -> None:
    rows = [
        _row(
            index=0,
            page=1,
            source_kind="table_html",
            text="TOTAUX DES MOUVEMENTS | | | 3 623,61 | 4 750,00",
            cells=["TOTAUX DES MOUVEMENTS", "", "", "3 623,61", "4 750,00"],
        ),
        _row(
            index=1,
            page=2,
            source_kind="table_html",
            text="TOTAUX DES MOUVEMENTS | | | 3 257,87 | 1 002,97",
            cells=["TOTAUX DES MOUVEMENTS", "", "", "3 257,87", "1 002,97"],
        ),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="societe_general", rows=rows)

    assert totals.debit_total == Decimal("6881.48")
    assert totals.credit_total == Decimal("5752.97")
    assert totals.validation_required is True


def test_control_total_extractor_reads_solde_precedent_and_nouveau_solde_side_words() -> None:
    rows = [
        _row(index=0, text="SOLDE PRECEDENT AU 01/05/2025 CREDIT 1 000,00 EUR"),
        _row(index=1, text="NOUVEAU SOLDE AU 31/05/2025 DEBIT 25,00 EUR"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="pouyanne", rows=rows)

    assert totals.opening_balance == Decimal("1000.00")
    assert totals.opening_balance_side == "credit"
    assert totals.closing_balance == Decimal("-25.00")
    assert totals.closing_balance_side == "debit"
    assert totals.validation_required is True


def test_control_total_extractor_reads_banque_populaire_creditor_debtor_labels() -> None:
    rows = [
        _row(index=0, text="TOTAL DES MOUVEMENTS CREDITEURS 1 310,00"),
        _row(index=1, text="TOTAL DES MOUVEMENTS DEBITEURS 1 586,62"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="banque_populaire", rows=rows)

    assert totals.credit_total == Decimal("1310.00")
    assert totals.debit_total == Decimal("1586.62")
    assert totals.validation_required is True


def test_control_total_extractor_sums_banque_populaire_concat_totals() -> None:
    rows = [
        _row(index=0, text="TOTAL DES MOUVEMENTS CREDITEURS 1 310,00"),
        _row(index=1, text="TOTAL DES MOUVEMENTS DEBITEURS 1 586,62"),
        _row(index=2, text="TOTAL DES MOUVEMENTS CREDITEURS 90,00"),
        _row(index=3, text="TOTAL DES MOUVEMENTS DEBITEURS 13,38"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="banque_populaire", rows=rows)

    assert totals.credit_total == Decimal("1400.00")
    assert totals.debit_total == Decimal("1600.00")
    assert totals.validation_required is True


def test_control_total_extractor_reads_banque_populaire_fused_photo_total_rows() -> None:
    rows = [
        _row(index=0, text="SOLDE OPERATION BRUIT 430,00 TOTAL DES MOUVEMENTS DEBITEURS .1049.07"),
        _row(index=1, text="TOTAL DES MOUVEMENTS DEBITEURS .1049.07"),
        _row(index=2, text="TOTAL DES MOUVEMENTS CREDITEURS 2600,00"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="banque_populaire", rows=rows)

    assert totals.debit_total == Decimal("1049.07")
    assert totals.credit_total == Decimal("2600.00")
    assert totals.validation_required is True


def test_control_total_extractor_marks_partial_banque_populaire_concat_totals_non_blocking() -> None:
    rows = [
        _row(index=0, page=1, text="TOTAL DES MOUVEMENTS CREDITEURS"),
        _row(index=1, page=2, text="TOTAL DES MOUVEMENTS CREDITEURS 90,00"),
        _row(index=2, page=2, text="TOTAL DES MOUVEMENTS DEBITEURS 13,38"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="banque_populaire", rows=rows)

    assert totals.credit_total == Decimal("90.00")
    assert totals.debit_total == Decimal("13.38")
    assert totals.validation_required is False


def test_control_total_extractor_reads_bami_opening_and_closing_balances() -> None:
    rows = [
        _row(index=0, text="ANCIEN SOLDE AU 01.03 1 234,56"),
        _row(index=1, text="NOUVEAU SOLDE AU 31.03 2 345,67"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="bami", rows=rows)

    assert totals.opening_balance == Decimal("1234.56")
    assert totals.closing_balance == Decimal("2345.67")
    assert totals.opening_balance_side == "credit"
    assert totals.closing_balance_side == "credit"
    assert totals.validation_required is True


def test_control_total_extractor_reads_qonto_entries_outputs_and_balances() -> None:
    rows = [
        _row(index=0, text="Solde au 01/03 + 1 000,00 EUR"),
        _row(index=1, text="Entrées + 150,00 EUR"),
        _row(index=2, text="Sorties - 42,00 EUR"),
        _row(index=3, text="Solde au 31/03 + 1 108,00 EUR"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="qonto", rows=rows)

    assert totals.credit_total == Decimal("150.00")
    assert totals.debit_total == Decimal("42.00")
    assert totals.opening_balance == Decimal("1000.00")
    assert totals.closing_balance == Decimal("1108.00")
    assert totals.opening_balance_side == "credit"
    assert totals.closing_balance_side == "credit"
    assert totals.validation_required is True


def test_control_total_extractor_reads_qonto_negative_balance() -> None:
    rows = [
        _row(index=0, text="Solde au 01/03 - 100,00 EUR"),
        _row(index=1, text="Solde au 31/03 + 50,00 EUR"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="qonto", rows=rows)

    assert totals.opening_balance == Decimal("-100.00")
    assert totals.opening_balance_side == "debit"
    assert totals.closing_balance == Decimal("50.00")
    assert totals.closing_balance_side == "credit"
    assert totals.validation_required is True


def test_control_total_extractor_sums_credit_agricole_multi_statement_totals() -> None:
    rows = [
        _row(index=0, text="Ancien solde crediteur au 01.10.2025 10,00"),
        _row(index=1, text="Total des operations 100,10 200,20"),
        _row(index=2, text="Nouveau solde crediteur au 31.10.2025 110,10"),
        _row(index=3, text="Ancien solde crediteur au 01.11.2025 110,10"),
        _row(index=4, text="Total des operations 300,30 400,40"),
        _row(index=5, text="Nouveau solde crediteur au 30.11.2025 210,20"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="credit_agricole", rows=rows)

    assert totals.debit_total == Decimal("400.40")
    assert totals.credit_total == Decimal("600.60")
    assert totals.validation_required is True


def test_control_total_extractor_marks_credit_agricole_partial_totals_as_unreliable() -> None:
    rows = [
        _row(index=0, text="Ancien solde crediteur au 30.04.2025 5,10"),
        _row(
            index=1,
            text="Total des operations 138,37",
            source_kind="table_html",
            cells=["", "", "Total des operations", "138,37", "", ""],
        ),
        _row(index=2, text="Nouveau solde crediteur au 31.05.2025 200,42"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="credit_agricole", rows=rows)

    assert totals.debit_total == Decimal("138.37")
    assert totals.credit_total == Decimal("0.00")
    assert totals.validation_required is False


def test_control_total_extractor_does_not_treat_short_dates_as_balances() -> None:
    rows = [
        _row(index=0, text="ANCIEN SOLDE AU 01.03"),
        _row(index=1, text="NOUVEAU SOLDE AU 31.03"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="bami", rows=rows)

    assert totals.opening_balance is None
    assert totals.closing_balance is None
    assert totals.validation_required is False


def test_control_total_extractor_reads_generic_creditor_debtor_balances() -> None:
    rows = [
        _row(index=0, text="ANCIEN SOLDE DEBITEUR AU 01.03 100,00"),
        _row(index=1, text="NOUVEAU SOLDE CREDITEUR AU 31.03 250,00"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="generic_bank", rows=rows)

    assert totals.opening_balance == Decimal("-100.00")
    assert totals.opening_balance_side == "debit"
    assert totals.closing_balance == Decimal("250.00")
    assert totals.closing_balance_side == "credit"
    assert totals.validation_required is True


def test_control_total_extractor_reads_lcl_totals_minus_opening_balance() -> None:
    rows = [
        _row(index=0, text="ANCIEN SOLDE"),
        _row(index=1, text="1 000,00"),
        _row(index=2, text="TOTAUX"),
        _row(index=3, text="1 250,00"),
        _row(index=4, text="300,00"),
        _row(index=5, text="SOLDE EN EUROS"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="lcl", rows=rows)

    assert totals.opening_balance == Decimal("1000.00")
    assert totals.debit_total == Decimal("250.00")
    assert totals.credit_total == Decimal("300.00")


def test_control_total_extractor_sums_lcl_concat_totals_per_statement() -> None:
    rows = [
        _row(index=0, page=1, text="ANCIEN SOLDE 1 000,00"),
        _row(index=1, page=1, text="TOTAUX"),
        _row(index=2, page=1, text="1 250,00"),
        _row(index=3, page=1, text="300,00"),
        _row(index=4, page=2, text="ANCIEN SOLDE 2 000,00"),
        _row(index=5, page=2, text="TOTAUX"),
        _row(index=6, page=2, text="2 400,00"),
        _row(index=7, page=2, text="900,00"),
    ]

    totals = StatementControlTotalExtractor().extract(bank_key="lcl", rows=rows)

    assert totals.opening_balance == Decimal("3000.00")
    assert totals.debit_total == Decimal("650.00")
    assert totals.credit_total == Decimal("1200.00")
    assert totals.validation_required is True


def _row(
    *,
    index: int,
    text: str,
    page: int = 1,
    source_kind: str = "rec_text",
    cells: list[str] | None = None,
) -> NormalizedOcrRow:
    return NormalizedOcrRow(
        page=page,
        row_index=index,
        source_kind=source_kind,
        text=text,
        cells=cells or [text],
    )


def _operation(
    *,
    index: int,
    debit: str | None = None,
    credit: str | None = None,
    label: str = "operation",
) -> ParsedBankStatementOperation:
    debit_value = Decimal(debit) if debit is not None else None
    credit_value = Decimal(credit) if credit is not None else None
    signed_amount = -(debit_value or Decimal("0")) if debit_value is not None else credit_value or Decimal("0")
    return ParsedBankStatementOperation(
        index=index,
        operation_date=date(2025, 1, index),
        booking_date=None,
        label=label,
        debit=debit_value,
        credit=credit_value,
        signed_amount=signed_amount,
        currency="EUR",
        source_page=1,
        raw_row_text="",
    )
