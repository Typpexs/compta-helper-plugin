# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from pathlib import Path
from statistics import median
from typing import Any

import pdfplumber

from compta_helper_mcp.backend.services.bank_statement_parsing.normalizer import OcrResultNormalizer

from .models import SettlementRow


class SettlementInputNormalizer:
    def __init__(self, *, ocr_normalizer: OcrResultNormalizer | None = None) -> None:
        self.ocr_normalizer = ocr_normalizer or OcrResultNormalizer()

    def normalize_ocr(self, raw_ocr_result: Any) -> list[SettlementRow]:
        rows = [
            SettlementRow(
                page=row.page,
                row_index=row.row_index,
                source_kind=row.source_kind,
                text=row.text,
                cells=list(row.cells),
                bbox=list(row.bbox) if row.bbox else None,
                polygon=[list(point) for point in row.polygon] if row.polygon else None,
                detection_polygon=[list(point) for point in row.detection_polygon]
                if row.detection_polygon
                else None,
                score=row.score,
            )
            for row in self.ocr_normalizer.normalize(raw_ocr_result)
        ]
        return [*rows, *self._reconstruct_text_lines(rows, source_kind="ocr_text_line")]

    def normalize_pdf_path(self, pdf_path: Path) -> list[SettlementRow]:
        pages_words: list[list[dict[str, Any]]] = []
        with pdfplumber.open(str(pdf_path)) as pdf:
            for page in pdf.pages:
                words = page.extract_words(use_text_flow=False, keep_blank_chars=False) or []
                pages_words.append([dict(word) for word in words])
        return self.normalize_pdf_words(pages_words)

    def normalize_pdf_words(self, pages_words: list[list[dict[str, Any]]]) -> list[SettlementRow]:
        rows: list[SettlementRow] = []
        row_index = 0
        for page_number, words in enumerate(pages_words, start=1):
            for word in words:
                text = " ".join(str(word.get("text") or "").split())
                if not text:
                    continue
                try:
                    bbox = [
                        float(word["x0"]),
                        float(word["top"]),
                        float(word["x1"]),
                        float(word["bottom"]),
                    ]
                except (KeyError, TypeError, ValueError):
                    continue
                rows.append(
                    SettlementRow(
                        page=page_number,
                        row_index=row_index,
                        source_kind="native_word",
                        text=text,
                        cells=[text],
                        bbox=bbox,
                    )
                )
                row_index += 1
        return [*rows, *self._reconstruct_text_lines(rows, source_kind="native_text_line")]

    def _reconstruct_text_lines(
        self,
        rows: list[SettlementRow],
        *,
        source_kind: str,
    ) -> list[SettlementRow]:
        positioned = [row for row in rows if row.bbox and len(row.bbox) == 4]
        if not positioned:
            return []
        heights = sorted(abs(float(row.bbox[3]) - float(row.bbox[1])) for row in positioned if row.bbox)
        tolerance = max(4.0, min(16.0, (median(heights) if heights else 10.0) * 0.7))
        groups: list[dict[str, Any]] = []
        for row in sorted(positioned, key=lambda item: (item.page, self._center_y(item), self._left(item))):
            center_y = self._center_y(row)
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

        line_rows: list[SettlementRow] = []
        next_index = max((row.row_index for row in rows), default=-1) + 1
        for group in groups:
            group_rows = sorted(group["rows"], key=self._left)
            text = " ".join(row.text for row in group_rows if row.text).strip()
            if not text:
                continue
            line_rows.append(
                SettlementRow(
                    page=int(group["page"]),
                    row_index=next_index,
                    source_kind=source_kind,
                    text=text,
                    cells=[row.text for row in group_rows],
                )
            )
            next_index += 1
        return line_rows

    @staticmethod
    def _left(row: SettlementRow) -> float:
        assert row.bbox is not None
        return float(row.bbox[0])

    @staticmethod
    def _center_y(row: SettlementRow) -> float:
        assert row.bbox is not None
        return (float(row.bbox[1]) + float(row.bbox[3])) / 2
