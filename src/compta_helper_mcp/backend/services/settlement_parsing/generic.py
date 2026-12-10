# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
import re
from statistics import median

from .base import BaseSettlementParser
from .detection import compact_settlement_text, detect_settlement_kind, normalized_settlement_text
from .models import SettlementItem, SettlementParseOutcome, SettlementRow


_DATE_RE = re.compile(r"(?<!\d)(\d{2})[./-](\d{2})[./-](\d{2}|\d{4})(?!\d)")
_COMPACT_DATE_RE = re.compile(r"(?<!\d)(\d{2})(\d{2})(\d{2})(?!\d)")
_SHORT_DATE_RE = re.compile(r"(?<!\d)\d{2}\s*[./-]\s*\d{2}(?:\s*[./-]\s*\d{2,4})?(?!\d)")
_AMOUNT_RE = re.compile(
    r"(?<![\d.,])(?P<amount>[-+]?\d{1,3}(?:[ \u00a0\u202f.]\d{3})*\s*[,.]\s*\d{2}|[-+]?\d+\s*[,.]\s*\d{2})(?!\d)"
)
_TOTAL_MARKERS = (
    "total a payer",
    "total du releve",
    "total releve",
    "total a debiter",
    "montant total",
    "somme totale",
    "net a debiter",
    "total des mouvements",
)
_DATE_MARKERS = (
    "date de reglement",
    "date reglement",
    "date de debit",
    "date du debit",
    "date de paiement",
    "debite le",
    "prelevement le",
)
_COUNT_WORDS = ("effet", "effets", "operation", "operations", "transaction", "transactions", "paiement", "paiements")
_LABEL_HEADERS = ("libelle", "tireur", "nom du tireur", "description", "operation", "commercant")
_REFERENCE_HEADERS = ("reference", "ref tire", "ref.", "n facture", "numero de facture")
_AMOUNT_HEADERS = ("montant", "somme", "a payer", "a debiter")


@dataclass(slots=True)
class _Candidate:
    items: list[SettlementItem]
    confidence: float


class GenericSettlementParser(BaseSettlementParser):
    parser_key = "generic_ocr_lcr_parser"
    parser_version = "2.0"

    total_markers = _TOTAL_MARKERS
    date_markers = _DATE_MARKERS
    label_headers = _LABEL_HEADERS
    reference_headers = _REFERENCE_HEADERS
    amount_headers = _AMOUNT_HEADERS

    def parse(self, rows: list[SettlementRow]) -> SettlementParseOutcome:
        settlement_kind = detect_settlement_kind(rows)
        settlement_date = self._extract_date(rows)
        if settlement_date is None:
            raise ValueError("settlement date not found")
        totals = self._extract_totals(rows)
        printed_count = self._extract_printed_count(rows)
        zero = Decimal("0.00")
        zero_totals = bool(totals) and all(total == zero for total in totals)
        # A printed zero total or a printed zero item count is structural proof
        # of an empty settlement, as long as neither contradicts the other.
        empty_evidence = (printed_count == 0 and (not totals or zero_totals)) or (
            zero_totals and printed_count in (None, 0)
        )
        if not totals and not empty_evidence:
            raise ValueError("settlement total not found")

        candidates = [
            self._geometry_candidate(rows),
            self._table_candidate(rows),
            self._text_candidate(rows, settlement_kind=settlement_kind),
        ]
        if empty_evidence:
            has_positive_item = any(
                item.amount > zero
                for candidate in candidates
                if candidate is not None
                for item in candidate.items
            )
            if not has_positive_item:
                return SettlementParseOutcome(
                    date=settlement_date,
                    total=zero,
                    items=[],
                    printed_item_count=printed_count,
                    confidence=1.0,
                )
        if not totals:
            raise ValueError("settlement total not found")
        errors: list[str] = []
        valid: list[tuple[_Candidate, Decimal]] = []
        for candidate in candidates:
            if candidate is None:
                continue
            for total in totals:
                try:
                    self._validate_candidate(
                        items=candidate.items,
                        total=total,
                        printed_count=printed_count,
                    )
                except ValueError as exc:
                    errors.append(str(exc))
                    continue
                valid.append((candidate, total))

        if not valid:
            if errors:
                priority = ("positive", "count", "sum", "labels", "items")
                for marker in priority:
                    matching = next((error for error in errors if marker in error), None)
                    if matching:
                        raise ValueError(matching)
                raise ValueError(errors[0])
            raise ValueError("settlement items not found")

        best, total = max(
            valid,
            key=lambda item: (item[0].confidence, len(item[0].items)),
        )
        return SettlementParseOutcome(
            date=settlement_date,
            total=total,
            items=best.items,
            printed_item_count=printed_count,
            confidence=best.confidence,
        )

    def _table_candidate(self, rows: list[SettlementRow]) -> _Candidate | None:
        table_rows = [row for row in rows if row.source_kind == "table_html" and row.cells]
        header_indexes: tuple[int, int | None, int] | None = None
        items: list[SettlementItem] = []
        for row in table_rows:
            normalized_cells = [normalized_settlement_text(cell) for cell in row.cells]
            label_index = self._header_index(normalized_cells, self.label_headers)
            amount_index = self._header_index(normalized_cells, self.amount_headers)
            if label_index is not None and amount_index is not None:
                header_indexes = (
                    label_index,
                    self._header_index(normalized_cells, self.reference_headers),
                    amount_index,
                )
                continue
            if header_indexes is None or self._is_total_text(row.text):
                continue
            label_index, reference_index, amount_index = header_indexes
            if label_index >= len(row.cells) or amount_index >= len(row.cells):
                continue
            amount = self._last_amount(row.cells[amount_index])
            if amount is None:
                continue
            label = self._clean_label(row.cells[label_index])
            reference = ""
            if reference_index is not None and reference_index < len(row.cells):
                reference = self._clean_reference(row.cells[reference_index])
            if label:
                items.append(SettlementItem(label=label, reference=reference, amount=amount))
        if not items:
            return None
        return _Candidate(items=items, confidence=0.92)

    def _geometry_candidate(self, rows: list[SettlementRow]) -> _Candidate | None:
        positioned = [row for row in rows if row.bbox and len(row.bbox) == 4]
        if len(positioned) < 4:
            return None
        slope = self._polygon_line_slope(positioned)
        groups = self._group_positioned_rows(positioned, slope=slope)
        header: tuple[float, float | None, float] | None = None
        header_page = 0
        header_y = 0.0
        for page, line_y, group in groups:
            label_row = self._header_row(group, self.label_headers)
            amount_row = self._header_row(group, self.amount_headers)
            if label_row is None or amount_row is None:
                continue
            reference_row = self._header_row(group, self.reference_headers)
            header = (
                self._adjusted_center_x(label_row, slope=slope),
                self._adjusted_center_x(reference_row, slope=slope) if reference_row else None,
                self._adjusted_center_x(amount_row, slope=slope),
            )
            header_page = page
            header_y = line_y
            break
        if header is None:
            return None

        label_x, reference_x, amount_x = header
        label_reference_boundary = (label_x + reference_x) / 2 if reference_x is not None else None
        reference_amount_boundary = (
            (reference_x + amount_x) / 2 if reference_x is not None else (label_x + amount_x) / 2
        )
        amount_margin = max(55.0, abs(amount_x - reference_amount_boundary) * 0.75)
        items: list[SettlementItem] = []
        for page, line_y, group in groups:
            if page < header_page or (page == header_page and line_y <= header_y):
                continue
            line_text = " ".join(row.text for row in group)
            if self._is_total_text(line_text) or self._is_header_text(line_text):
                continue
            amount_candidates: list[tuple[SettlementRow, Decimal]] = []
            for row in group:
                value = self._single_amount(row.text)
                if value is None:
                    continue
                row_x = self._adjusted_center_x(row, slope=slope)
                if abs(row_x - amount_x) <= amount_margin:
                    amount_candidates.append((row, value))
            if len(amount_candidates) != 1:
                continue
            amount_row, amount = amount_candidates[0]
            label_parts: list[str] = []
            reference_parts: list[str] = []
            for row in sorted(group, key=lambda candidate: self._adjusted_center_x(candidate, slope=slope)):
                if row is amount_row:
                    continue
                row_x = self._adjusted_center_x(row, slope=slope)
                if label_reference_boundary is None:
                    if row_x < reference_amount_boundary:
                        label_parts.append(row.text)
                elif row_x < label_reference_boundary:
                    label_parts.append(row.text)
                elif row_x < reference_amount_boundary:
                    reference_parts.append(row.text)
            label = self._clean_label(" ".join(label_parts))
            reference = self._clean_reference(" ".join(reference_parts))
            if label:
                items.append(SettlementItem(label=label, reference=reference, amount=amount))
        if not items:
            return None
        return _Candidate(items=items, confidence=0.96)

    def _text_candidate(
        self,
        rows: list[SettlementRow],
        *,
        settlement_kind: str | None,
    ) -> _Candidate | None:
        text_rows = [
            row
            for row in rows
            if row.source_kind != "table_html" and not row.bbox
        ]
        if settlement_kind == "card_deferred":
            card_items = self._card_text_items(text_rows)
            if card_items:
                return _Candidate(items=card_items, confidence=0.86)
        items: list[SettlementItem] = []
        pending_label_parts: list[str] = []
        for row in text_rows:
            text = " ".join(row.text.split())
            if not text:
                continue
            normalized = normalized_settlement_text(text)
            if self._is_technical_text(normalized):
                pending_label_parts.clear()
                continue
            amounts = self._amounts(text)
            if not amounts:
                cleaned = self._clean_label(text)
                if cleaned:
                    pending_label_parts.append(cleaned)
                continue
            if len(amounts) != 1:
                pending_label_parts.clear()
                continue
            match, amount = amounts[0]
            label_fragment = self._clean_label(text[: match.start()])
            if settlement_kind == "card_deferred":
                label_fragment = self._clean_card_label(label_fragment)
            label = self._clean_label(" ".join([*pending_label_parts, label_fragment]))
            pending_label_parts.clear()
            if label:
                items.append(SettlementItem(label=label, reference="", amount=amount))
        if not items:
            return None
        return _Candidate(items=items, confidence=0.76)

    def _card_text_items(self, rows: list[SettlementRow]) -> list[SettlementItem]:
        items: list[SettlementItem] = []
        for index, row in enumerate(rows):
            normalized = normalized_settlement_text(row.text)
            amounts = self._amounts(row.text)
            if "carte" not in normalized or not amounts:
                continue
            match, amount = amounts[-1]
            label = self._clean_card_label(self._clean_label(row.text[: match.start()]))
            if not label:
                continue
            for detail_row in rows[index + 1 : index + 3]:
                detail_normalized = normalized_settlement_text(detail_row.text)
                if "carte" in detail_normalized or self._is_total_text(detail_row.text):
                    break
                detail_amounts = self._amounts(detail_row.text)
                if re.search(r"\beur\b", detail_normalized) and detail_amounts:
                    amount = detail_amounts[-1][1]
                    break
            items.append(SettlementItem(label=label, reference="", amount=amount))
        return items

    def _extract_date(self, rows: list[SettlementRow]) -> date | None:
        for index, row in enumerate(rows):
            normalized = normalized_settlement_text(row.text)
            if not any(marker in normalized for marker in self.date_markers) and not self._is_total_text(row.text):
                continue
            nearby = [row.text]
            for candidate in rows[index + 1 : index + 3]:
                if candidate.page == row.page:
                    nearby.append(candidate.text)
            for text in nearby:
                parsed = self._date_in_text(text)
                if parsed is not None:
                    return parsed
        return None

    def _extract_totals(self, rows: list[SettlementRow]) -> list[Decimal]:
        totals: list[Decimal] = []
        for index, row in enumerate(rows):
            if not self._is_total_text(row.text):
                continue
            amount = self._last_amount(row.text)
            if amount is not None:
                totals.append(amount)
                continue
            for candidate in rows[index + 1 : index + 3]:
                if candidate.page != row.page:
                    continue
                amount = self._last_amount(candidate.text)
                if amount is not None:
                    totals.append(amount)
                    break
        return list(dict.fromkeys(totals))

    def _extract_printed_count(self, rows: list[SettlementRow]) -> int | None:
        words = "|".join(re.escape(word) for word in self._count_words())
        before_re = re.compile(rf"(?<!\d)(\d{{1,4}})\s*(?:{words})\b")
        after_re = re.compile(
            rf"\b(?:nombre\s+d[ '\u2019]?\s*)?(?:{words})\s*[^a-z0-9]{{0,3}}\s*(\d{{1,4}})(?!\d)"
        )
        for row in rows:
            normalized = normalized_settlement_text(row.text)
            for pattern in (before_re, after_re):
                match = pattern.search(normalized)
                if match:
                    return int(match.group(1))
        return None

    def _validate_candidate(
        self,
        *,
        items: list[SettlementItem],
        total: Decimal,
        printed_count: int | None,
    ) -> None:
        if not items:
            raise ValueError("settlement items not found")
        if any(not item.label.strip() for item in items):
            raise ValueError("settlement item labels are required")
        if any(item.amount <= 0 for item in items) or total <= 0:
            raise ValueError("settlement amounts must be positive")
        if printed_count is not None and printed_count != len(items):
            raise ValueError("settlement item count does not match printed count")
        item_sum = sum((item.amount for item in items), Decimal("0.00")).quantize(Decimal("0.01"))
        if item_sum != total:
            raise ValueError("settlement item sum does not match total")

    def _polygon_line_slope(self, rows: list[SettlementRow]) -> float:
        slopes: list[float] = []
        for row in rows:
            polygon = row.polygon or row.detection_polygon
            if not polygon or len(polygon) < 2:
                continue
            try:
                x0, y0 = float(polygon[0][0]), float(polygon[0][1])
                x1, y1 = float(polygon[1][0]), float(polygon[1][1])
            except (IndexError, TypeError, ValueError):
                continue
            if abs(x1 - x0) < 30.0:
                continue
            slopes.append((y1 - y0) / (x1 - x0))
        return -float(median(slopes)) if len(slopes) >= 3 else 0.0

    def _group_positioned_rows(
        self,
        rows: list[SettlementRow],
        *,
        slope: float,
    ) -> list[tuple[int, float, list[SettlementRow]]]:
        heights = sorted(abs(float(row.bbox[3]) - float(row.bbox[1])) for row in rows if row.bbox)
        tolerance = max(8.0, min(20.0, (median(heights) if heights else 12.0) * 0.9))
        groups: list[tuple[int, float, list[SettlementRow]]] = []
        for row in sorted(rows, key=lambda candidate: (candidate.page, self._line_y(candidate, slope=slope), self._bbox_left(candidate))):
            line_y = self._line_y(row, slope=slope)
            for index, (page, center_y, group) in enumerate(groups):
                if page == row.page and abs(center_y - line_y) <= tolerance:
                    group.append(row)
                    new_y = (center_y * (len(group) - 1) + line_y) / len(group)
                    groups[index] = (page, new_y, group)
                    break
            else:
                groups.append((row.page, line_y, [row]))
        return [
            (page, line_y, sorted(group, key=lambda candidate: self._adjusted_center_x(candidate, slope=slope)))
            for page, line_y, group in groups
        ]

    def _header_row(self, rows: list[SettlementRow], markers: tuple[str, ...]) -> SettlementRow | None:
        return next(
            (
                row
                for row in rows
                if any(marker in normalized_settlement_text(row.text) for marker in markers)
            ),
            None,
        )

    def _header_index(self, cells: list[str], markers: tuple[str, ...]) -> int | None:
        for index, cell in enumerate(cells):
            if any(marker in cell for marker in markers):
                return index
        return None

    def _count_words(self) -> tuple[str, ...]:
        return _COUNT_WORDS

    def _is_total_text(self, text: str) -> bool:
        normalized = normalized_settlement_text(text)
        compact = compact_settlement_text(normalized)
        if normalized.startswith("total ") or normalized == "total":
            return True
        return any(
            marker in normalized or compact_settlement_text(marker) in compact
            for marker in self.total_markers
        )

    def _is_header_text(self, text: str) -> bool:
        normalized = normalized_settlement_text(text)
        return (
            any(marker in normalized for marker in self.label_headers)
            and any(marker in normalized for marker in self.amount_headers)
        )

    def _is_technical_text(self, normalized: str) -> bool:
        if self._is_total_text(normalized) or self._is_header_text(normalized):
            return True
        if any(marker in normalized for marker in self.date_markers):
            return True
        if any(re.search(rf"\b{re.escape(word)}\b", normalized) for word in self._count_words()):
            return True
        compact = compact_settlement_text(normalized)
        return any(
            marker in compact
            for marker in (
                "relevelcr",
                "relevedelettresdechange",
                "avisdebitdifferecarte",
                "cartesadebitdiffere",
            )
        )

    def _date_in_text(self, text: str) -> date | None:
        normalized = normalized_settlement_text(text)
        match = _DATE_RE.search(normalized)
        if match:
            day, month, year = (int(part) for part in match.groups())
            if year < 100:
                year += 2000
            try:
                return date(year, month, day)
            except ValueError:
                return None
        match = _COMPACT_DATE_RE.search(normalized)
        if match:
            day, month, year = (int(part) for part in match.groups())
            try:
                return date(2000 + year, month, day)
            except ValueError:
                return None
        month_numbers = {
            "janvier": 1,
            "fevrier": 2,
            "mars": 3,
            "avril": 4,
            "mai": 5,
            "juin": 6,
            "juillet": 7,
            "aout": 8,
            "septembre": 9,
            "octobre": 10,
            "novembre": 11,
            "decembre": 12,
        }
        textual_match = re.search(
            rf"(?<!\d)(\d{{1,2}})\s*({'|'.join(month_numbers)})\s*(\d{{4}})(?!\d)",
            normalized,
        )
        if textual_match:
            try:
                return date(
                    int(textual_match.group(3)),
                    month_numbers[textual_match.group(2)],
                    int(textual_match.group(1)),
                )
            except ValueError:
                return None
        split_month_match = re.search(
            r"(?<!\d)(\d{1,2})\s+((?:[a-z]+\s+){1,3})(\d{4})(?!\d)",
            normalized,
        )
        if split_month_match:
            compact_month = re.sub(r"\s+", "", split_month_match.group(2))
            month_number = month_numbers.get(compact_month)
            if month_number is not None:
                try:
                    return date(
                        int(split_month_match.group(3)),
                        month_number,
                        int(split_month_match.group(1)),
                    )
                except ValueError:
                    return None
        return None

    def _amounts(self, text: str) -> list[tuple[re.Match[str], Decimal]]:
        amounts: list[tuple[re.Match[str], Decimal]] = []
        for match in _AMOUNT_RE.finditer(text):
            value = self._parse_amount(match.group("amount"))
            if value is not None:
                amounts.append((match, value))
        return amounts

    def _single_amount(self, text: str) -> Decimal | None:
        amounts = self._amounts(text)
        return amounts[0][1] if len(amounts) == 1 else None

    def _last_amount(self, text: str) -> Decimal | None:
        amounts = self._amounts(text)
        return amounts[-1][1] if amounts else None

    def _parse_amount(self, raw: str) -> Decimal | None:
        normalized = raw.replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
        if "," in normalized:
            normalized = normalized.replace(".", "").replace(",", ".")
        try:
            return Decimal(normalized).quantize(Decimal("0.01"))
        except InvalidOperation:
            return None

    def _clean_label(self, text: str) -> str:
        cleaned = re.sub(r"\bmontant\b\s*[:=-]?", " ", text, flags=re.IGNORECASE)
        cleaned = cleaned.replace("|", " ")
        return " ".join(cleaned.split()).strip(" -:;|")

    def _clean_reference(self, text: str) -> str:
        normalized = " ".join(text.split()).strip(" -:;|")
        if not normalized or set(normalized) <= {"0", " ", "-"}:
            return ""
        return normalized

    def _clean_card_label(self, text: str) -> str:
        matches = list(_SHORT_DATE_RE.finditer(text))
        if matches:
            text = text[matches[-1].end() :]
        text = re.sub(r"^\s*carte\b\s*", "", text, flags=re.IGNORECASE)
        return self._clean_label(text)

    def _line_y(self, row: SettlementRow, *, slope: float) -> float:
        return self._bbox_center_y(row) + slope * self._bbox_center_x(row)

    def _adjusted_center_x(self, row: SettlementRow | None, *, slope: float) -> float:
        assert row is not None
        return self._bbox_center_x(row) - slope * self._bbox_center_y(row)

    @staticmethod
    def _bbox_left(row: SettlementRow) -> float:
        assert row.bbox is not None
        return float(row.bbox[0])

    @staticmethod
    def _bbox_center_x(row: SettlementRow) -> float:
        assert row.bbox is not None
        return (float(row.bbox[0]) + float(row.bbox[2])) / 2

    @staticmethod
    def _bbox_center_y(row: SettlementRow) -> float:
        assert row.bbox is not None
        return (float(row.bbox[1]) + float(row.bbox[3])) / 2
