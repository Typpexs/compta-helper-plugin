# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from abc import ABC, abstractmethod
from decimal import Decimal, InvalidOperation
import re

from compta_helper_mcp.backend.services.bank_statement_parsing.models import NormalizedOcrRow


def estimate_polygon_x_slope_from_rows(
    rows: list[NormalizedOcrRow],
    *,
    min_token_width: float = 80.0,
    min_token_count: int = 8,
) -> float | None:
    """Estimate the column x-slope from OCR token polygon top edges.

    Token polygons follow the detected text baseline, so the median top-edge
    slope measures the physical page tilt directly, independently of where
    dates or amounts sit in the layout. Returns ``None`` when too few wide
    tokens expose a polygon.
    """
    line_slopes: list[float] = []
    for row in rows:
        if not row.bbox or len(row.bbox) != 4:
            continue
        polygon = row.polygon or row.detection_polygon
        if not polygon or len(polygon) < 2:
            continue
        try:
            x0, y0 = float(polygon[0][0]), float(polygon[0][1])
            x1, y1 = float(polygon[1][0]), float(polygon[1][1])
        except (TypeError, ValueError, IndexError):
            continue
        dx = x1 - x0
        if abs(dx) < min_token_width:
            continue
        line_slopes.append((y1 - y0) / dx)
    if len(line_slopes) < min_token_count:
        return None
    line_slopes.sort()
    median_line_slope = line_slopes[len(line_slopes) // 2]
    return -median_line_slope


LABEL_RESIDUAL_RE = re.compile(r"[^\W_]", re.UNICODE)


class AmountAnchoredGeometryParser(ABC):
    """Common geometry primitives for bank parsers that anchor operations on amounts."""

    date_re: re.Pattern[str]
    amount_re: re.Pattern[str]
    compact_cent_amount_re: re.Pattern[str] | None = re.compile(r"\d{3,}")
    max_line_y_tolerance = 22.0

    @abstractmethod
    def normalize_line(self, text: str) -> str:
        raise NotImplementedError

    @abstractmethod
    def compact(self, text: str) -> str:
        raise NotImplementedError

    @abstractmethod
    def is_noise_compact(self, compact: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    def is_footer_or_summary_compact(self, compact: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    def is_operation_header_compact(self, compact: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    def clean_label(self, text: str) -> str:
        raise NotImplementedError

    def is_reference_date(self, normalized: str, match: re.Match[str]) -> bool:
        return False

    def positioned_rows(self, rows: list[NormalizedOcrRow]) -> list[NormalizedOcrRow]:
        return [row for row in rows if row.bbox and len(row.bbox) == 4]

    def group_positioned_line_rows(
        self,
        rows: list[NormalizedOcrRow],
        *,
        column_model: dict[str, float] | None = None,
    ) -> list[list[NormalizedOcrRow]]:
        tolerance = self.line_group_y_tolerance(rows)
        groups: list[dict[str, object]] = []
        for row in sorted(
            self.positioned_rows(rows),
            key=lambda item: (self.row_line_y(item, column_model=column_model), self.bbox_left(item)),
        ):
            center_y = self.row_line_y(row, column_model=column_model)
            for group in groups:
                if group["page"] == row.page and abs(float(group["center_y"]) - center_y) <= tolerance:
                    group_rows = group["rows"]
                    assert isinstance(group_rows, list)
                    group_rows.append(row)
                    group["center_y"] = (
                        float(group["center_y"]) * (len(group_rows) - 1) + center_y
                    ) / len(group_rows)
                    break
            else:
                groups.append({"page": row.page, "center_y": center_y, "rows": [row]})

        line_groups: list[list[NormalizedOcrRow]] = []
        for group in groups:
            group_rows = group["rows"]
            assert isinstance(group_rows, list)
            line_groups.append(sorted(group_rows, key=self.bbox_left))
        return line_groups

    def line_group_y_tolerance(self, rows: list[NormalizedOcrRow]) -> float:
        heights = sorted(
            abs(float(row.bbox[3]) - float(row.bbox[1]))
            for row in rows
            if row.bbox and len(row.bbox) == 4
        )
        if not heights:
            return 18.0
        median_height = heights[len(heights) // 2]
        centers = sorted(
            self.bbox_center_y(row)
            for row in rows
            if row.bbox and len(row.bbox) == 4
        )
        gaps = [
            right - left
            for left, right in zip(centers, centers[1:], strict=False)
            if right - left > median_height * 0.45
        ]
        line_gap_hint = gaps[len(gaps) // 2] * 0.32 if gaps else median_height * 0.75
        return max(
            10.0,
            min(
                self.max_line_y_tolerance,
                22.0,
                max(median_height * 0.65, line_gap_hint),
            ),
        )

    def row_line_y(
        self,
        row: NormalizedOcrRow,
        *,
        column_model: dict[str, float] | None,
    ) -> float:
        center_y = self.bbox_center_y(row)
        slope = (column_model or {}).get("x_slope_per_y")
        if slope is None:
            return center_y
        return center_y + slope * self.bbox_center_x(row)

    def column_adjusted_x(
        self,
        row: NormalizedOcrRow,
        raw_x: float,
        *,
        column_model: dict[str, float],
    ) -> float:
        slope = column_model.get("x_slope_per_y")
        if slope is None:
            return raw_x
        return raw_x - slope * self.bbox_center_y(row)

    def operation_amount_candidates(
        self,
        line_group: list[NormalizedOcrRow],
        *,
        column_model: dict[str, float],
    ) -> list[tuple[NormalizedOcrRow, str, float]]:
        candidates: list[tuple[NormalizedOcrRow, str, float]] = []
        for row in line_group:
            normalized = self.normalize_line(row.text)
            compact = self.compact(normalized)
            if (
                not normalized
                or self.is_footer_or_summary_compact(compact)
                or self.is_operation_header_compact(compact)
            ):
                continue
            for match in self.amount_re.finditer(normalized):
                amount_text = self.amount_text_for_match(match)
                raw_amount_x = self.amount_center_x(row, amount_text=amount_text)
                amount_x = self.column_adjusted_x(row, raw_amount_x, column_model=column_model)
                if self.amount_is_in_operation_column(amount_x, column_model=column_model):
                    candidates.append((row, amount_text, amount_x))
            compact_amount_text = self.compact_cent_amount_text_for_row(row)
            if compact_amount_text is None:
                continue
            amount_x = self.column_adjusted_x(
                row,
                self.bbox_center_x(row),
                column_model=column_model,
            )
            if self.amount_is_in_operation_column(amount_x, column_model=column_model):
                candidates.append((row, compact_amount_text, amount_x))
        return candidates

    @staticmethod
    def amount_text_for_match(match: re.Match[str]) -> str:
        groups = match.groupdict()
        amount = groups.get("amount")
        if not amount:
            return match.group(0).strip()
        sign = groups.get("sign") or ""
        trailing_sign = groups.get("trailing_sign") or ""
        return f"{sign}{amount}{trailing_sign}".strip()

    def compact_cent_amount_text_for_row(self, row: NormalizedOcrRow) -> str | None:
        normalized = self.normalize_line(row.text)
        if self.compact_cent_amount_re is None or not self.compact_cent_amount_re.fullmatch(normalized):
            return None
        integer_part = normalized[:-2]
        cents = normalized[-2:]
        if not integer_part:
            return None
        return f"{integer_part},{cents}"

    def amount_is_in_operation_column(self, amount_x: float, *, column_model: dict[str, float]) -> bool:
        debit_x = column_model.get("debit_x")
        credit_x = column_model.get("credit_x")
        if debit_x is None or credit_x is None:
            return True
        left_amount_column = min(debit_x, credit_x)
        column_span = abs(credit_x - debit_x)
        margin = max(110.0, min(260.0, column_span * 0.75))
        return amount_x >= left_amount_column - margin

    def infer_side(
        self,
        *,
        amount_row: NormalizedOcrRow,
        amount_text: str | None = None,
        column_model: dict[str, float],
    ) -> str | None:
        debit_x = column_model.get("debit_x")
        credit_x = column_model.get("credit_x")
        if debit_x is None or credit_x is None:
            return None
        raw_amount_x = self.amount_center_x(amount_row, amount_text=amount_text)
        amount_x = self.column_adjusted_x(amount_row, raw_amount_x, column_model=column_model)
        if debit_x < credit_x:
            column_span = credit_x - debit_x
            midpoint = debit_x + column_span / 2
            debit_margin = max(12.0, min(35.0, column_span * 0.15))
            return "debit" if amount_x <= midpoint + debit_margin else "credit"
        return "debit" if abs(amount_x - debit_x) <= abs(amount_x - credit_x) else "credit"

    def label_between(
        self,
        *,
        rows: list[NormalizedOcrRow],
        date_row: NormalizedOcrRow,
        amount_row: NormalizedOcrRow,
        column_model: dict[str, float],
    ) -> str:
        debit_x = column_model.get("debit_x")
        credit_x = column_model.get("credit_x")
        amount_column_left = min(
            value for value in (debit_x, credit_x) if value is not None
        ) if debit_x is not None or credit_x is not None else self.bbox_left(amount_row)
        label_x = column_model.get("label_x")
        left_limit = self.bbox_right(date_row)
        if label_x is not None:
            left_limit = min(label_x - 140.0, left_limit)
        right_limit = min(self.bbox_left(amount_row), amount_column_left) - 40.0

        parts: list[str] = []
        for row in self.rows_in_reading_order(rows, column_model=column_model):
            center_x = self.column_adjusted_x(row, self.bbox_center_x(row), column_model=column_model)
            if center_x < left_limit or center_x > right_limit:
                continue
            text = self.normalize_line(row.text)
            if row is date_row:
                # This row is the one that supplied the operation date, so the
                # dates and amounts printed on it are column values, whatever
                # wording the read fused onto them.
                text = self.normalize_line(
                    self.amount_re.sub(" ", self.date_re.sub(" ", text))
                )
            compact = self.compact(text)
            if (
                not text
                or not self.row_carries_label_text(row, text)
                or self.is_operation_header_compact(compact)
                or self.is_noise_compact(compact)
                or self.is_footer_or_summary_compact(compact)
            ):
                continue
            cleaned = self.clean_label(text)
            if cleaned:
                parts.append(cleaned)
        return self.clean_label(" ".join(parts))

    def row_carries_label_text(self, row: NormalizedOcrRow, text: str) -> bool:
        """True when the row holds wording, not just a column value.

        A row is refused only when nothing is left of it once dates and
        amounts are taken out, which is what a date or an amount column looks
        like. Refusing every row that merely *contains* one of them costs the
        operation everything printed after its first word, because a card or
        cheque line is commonly read as one fragment naming the counterparty
        and ending with the day it was made.
        """
        if self.compact_cent_amount_text_for_row(row) is not None:
            return False
        residual = self.amount_re.sub(" ", self.date_re.sub(" ", text))
        return bool(LABEL_RESIDUAL_RE.search(residual))

    def rows_in_reading_order(
        self,
        rows: list[NormalizedOcrRow],
        *,
        column_model: dict[str, float] | None,
    ) -> list[NormalizedOcrRow]:
        """Order rows the way the statement prints them: line by line, left to right.

        Fragments of one printed line rarely share an exact vertical centre,
        so ordering on that centre alone interleaves a line's own pieces. Rows
        close enough vertically to overlap belong to the same printed line and
        are read left to right; the lines themselves keep their vertical order.
        """
        ordered = sorted(
            rows,
            key=lambda item: (self.row_line_y(item, column_model=column_model), self.bbox_left(item)),
        )
        lines: list[list[NormalizedOcrRow]] = []
        for row in ordered:
            if lines and self.rows_share_a_printed_line(
                lines[-1][0], row, column_model=column_model
            ):
                lines[-1].append(row)
            else:
                lines.append([row])
        return [row for line in lines for row in sorted(line, key=self.bbox_left)]

    def rows_share_a_printed_line(
        self,
        first: NormalizedOcrRow,
        second: NormalizedOcrRow,
        *,
        column_model: dict[str, float] | None,
    ) -> bool:
        gap = abs(
            self.row_line_y(second, column_model=column_model)
            - self.row_line_y(first, column_model=column_model)
        )
        return gap <= max(self.bbox_height(first), self.bbox_height(second)) / 2

    def extract_movement_control_totals(
        self,
        rows: list[NormalizedOcrRow],
        *,
        line_prefixes: tuple[str, ...],
        source_kinds: frozenset[str] = frozenset({"rec_text", "rec_text_line", "text_block", "table_html"}),
    ) -> tuple[Decimal, Decimal] | None:
        """Read the statement's own printed movement totals when OCR exposes them.

        Statements print one debit and one credit movements total each, so
        concatenated documents contribute one pair per statement. A total line
        whose side keyword was garbled by OCR is assigned by elimination.
        Returns ``(debit_total, credit_total)`` or ``None`` when either side is
        missing or unreadable.
        """
        positioned_rows = [
            row
            for row in self.positioned_rows(rows)
            if row.source_kind in source_kinds
        ]
        if not positioned_rows:
            return None

        debit_totals: list[Decimal] = []
        credit_totals: list[Decimal] = []
        unsided_totals: list[Decimal] = []
        rows_by_page: dict[int, list[NormalizedOcrRow]] = {}
        for row in positioned_rows:
            rows_by_page.setdefault(row.page, []).append(row)

        for _page, page_rows in sorted(rows_by_page.items()):
            column_model = self.movement_totals_column_model(page_rows)
            for line_group in self.group_positioned_line_rows(page_rows, column_model=column_model):
                text = self.normalize_line(
                    " ".join(row.text for row in sorted(line_group, key=self.bbox_left) if row.text)
                )
                compact = self.compact(text)
                if not compact.startswith(line_prefixes):
                    continue
                is_debit = "DEBIT" in compact
                is_credit = "CREDIT" in compact
                if not is_debit and not is_credit:
                    # A single totals line listing both columns keeps the
                    # table's debit-left / credit-right order.
                    pair = self._movement_total_amount_pair(text)
                    if pair is not None:
                        debit_totals.append(pair[0])
                        credit_totals.append(pair[1])
                        continue
                amount = self._movement_total_amount(text)
                if amount is None:
                    continue
                if is_debit and not is_credit:
                    debit_totals.append(amount)
                elif is_credit and not is_debit:
                    credit_totals.append(amount)
                else:
                    unsided_totals.append(amount)

        while unsided_totals and len(debit_totals) < len(credit_totals):
            debit_totals.append(unsided_totals.pop(0))
        while unsided_totals and len(credit_totals) < len(debit_totals):
            credit_totals.append(unsided_totals.pop(0))

        if not debit_totals or not credit_totals or len(debit_totals) != len(credit_totals):
            return None
        return sum(debit_totals, Decimal("0")), sum(credit_totals, Decimal("0"))

    def movement_totals_column_model(self, page_rows: list[NormalizedOcrRow]) -> dict[str, float]:
        polygon_x_slope = self.estimate_polygon_x_slope(page_rows)
        return {"x_slope_per_y": polygon_x_slope if polygon_x_slope is not None else 0.0}

    def _movement_total_amount_pair(self, text: str) -> tuple[Decimal, Decimal] | None:
        matches = list(self.amount_re.finditer(text))
        if len(matches) != 2:
            return None
        values: list[Decimal] = []
        for match in matches:
            groups = match.groupdict()
            amount_text = groups.get("amount") or match.group(0)
            value = self._movement_total_decimal(amount_text)
            if value is None:
                return None
            values.append(value)
        return values[0], values[1]

    def _movement_total_amount(self, text: str) -> Decimal | None:
        matches = list(self.amount_re.finditer(text))
        if matches:
            groups = matches[-1].groupdict()
            amount_text = groups.get("amount") or matches[-1].group(0)
            return self._movement_total_decimal(amount_text)
        # Totals always carry cents; a trailing digit run without a separator
        # is a compact-cents OCR read of the total amount.
        compact_match = re.search(r"(?<![\d,.])(\d{3,})\s*€?\s*$", text)
        if compact_match is None:
            return None
        digits = compact_match.group(1)
        return self._movement_total_decimal(f"{digits[:-2]},{digits[-2:]}")

    @staticmethod
    def _movement_total_decimal(raw: str) -> Decimal | None:
        normalized = str(raw).replace(" ", "").replace(" ", "").replace(" ", "")
        if "," in normalized:
            normalized = normalized.replace(".", "").replace(",", ".")
        normalized = normalized.strip("+-")
        try:
            return abs(Decimal(normalized)).quantize(Decimal("0.01"))
        except InvalidOperation:
            return None

    def estimate_polygon_x_slope(
        self,
        rows: list[NormalizedOcrRow],
        *,
        min_token_width: float = 80.0,
        min_token_count: int = 8,
    ) -> float | None:
        return estimate_polygon_x_slope_from_rows(
            self.positioned_rows(rows),
            min_token_width=min_token_width,
            min_token_count=min_token_count,
        )

    def estimate_column_x_slope(self, rows: list[NormalizedOcrRow]) -> float:
        points: list[tuple[float, float]] = []
        for line_group in self.group_positioned_line_rows(rows):
            candidates: list[tuple[float, float]] = []
            for row in line_group:
                normalized = self.normalize_line(row.text)
                for match in self.date_re.finditer(normalized):
                    if self.is_reference_date(normalized, match):
                        continue
                    candidates.append(
                        (
                            self.date_match_x(row, normalized, match),
                            self.bbox_center_y(row),
                        )
                    )
            if candidates:
                points.append(min(candidates, key=lambda candidate: candidate[0]))

        if len(points) < 3:
            return 0.0
        y_values = [point[1] for point in points]
        if max(y_values) - min(y_values) < 160.0:
            return 0.0
        if len(points) == 3 and max(y_values) - min(y_values) < 320.0:
            return 0.0
        mean_x = sum(point[0] for point in points) / len(points)
        mean_y = sum(y_values) / len(points)
        denominator = sum((y - mean_y) ** 2 for _x, y in points)
        if denominator <= 0:
            return 0.0
        slope = sum((y - mean_y) * (x - mean_x) for x, y in points) / denominator
        if abs(slope) > 0.6:
            return 0.0
        return slope

    def date_match_x(self, row: NormalizedOcrRow, normalized: str, match: re.Match[str]) -> float:
        if not row.bbox:
            return self.bbox_left(row)
        left = float(row.bbox[0])
        right = float(row.bbox[2])
        if not normalized:
            return left
        center_ratio = ((match.start() + match.end()) / 2) / max(len(normalized), 1)
        return left + (right - left) * center_ratio

    def amount_center_x(self, row: NormalizedOcrRow, *, amount_text: str | None) -> float:
        if not amount_text or row.bbox is None:
            return self.bbox_center_x(row)

        normalized = self.normalize_line(row.text)
        if not normalized:
            return self.bbox_center_x(row)

        amount_match: re.Match[str] | None = None
        for match in self.amount_re.finditer(normalized):
            candidate = self.amount_text_for_match(match)
            unsigned_candidate = match.groupdict().get("amount") or match.group(0).strip()
            if candidate == amount_text or unsigned_candidate == amount_text:
                amount_match = match
        if amount_match is None:
            return self.bbox_center_x(row)

        left = float(row.bbox[0])
        right = float(row.bbox[2])
        width = right - left
        trailing_text = normalized[amount_match.end() :].strip()
        trailing_meaningful_text = re.sub(r"[^A-Za-z0-9]", "", trailing_text)
        if not trailing_meaningful_text and width > 400:
            return right - min(max(width * 0.03, 20.0), 80.0)

        text_len = max(len(normalized), 1)
        amount_ratio = ((amount_match.start() + amount_match.end()) / 2) / text_len
        return left + (right - left) * amount_ratio

    def cluster_centers(self, values: list[float], *, max_gap: float) -> list[tuple[float, int]]:
        if not values:
            return []
        clusters: list[list[float]] = []
        for value in sorted(values):
            if not clusters or value - clusters[-1][-1] > max_gap:
                clusters.append([value])
            else:
                clusters[-1].append(value)
        return [(sum(cluster) / len(cluster), len(cluster)) for cluster in clusters]

    def bbox_left(self, row: NormalizedOcrRow) -> float:
        assert row.bbox is not None
        return float(row.bbox[0])

    def bbox_right(self, row: NormalizedOcrRow) -> float:
        assert row.bbox is not None
        return float(row.bbox[2])

    def bbox_center_x(self, row: NormalizedOcrRow) -> float:
        assert row.bbox is not None
        return (float(row.bbox[0]) + float(row.bbox[2])) / 2

    def bbox_center_y(self, row: NormalizedOcrRow) -> float:
        assert row.bbox is not None
        return (float(row.bbox[1]) + float(row.bbox[3])) / 2

    def bbox_height(self, row: NormalizedOcrRow) -> float:
        assert row.bbox is not None
        return abs(float(row.bbox[3]) - float(row.bbox[1]))
