# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

import ast
from html.parser import HTMLParser
from typing import Any

from compta_helper_mcp.backend.services.bank_statement_parsing.models import NormalizedOcrRow


class _HtmlTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._in_cell = False
        self._current_text: list[str] = []
        self._current_row: list[str] = []
        self.rows: list[list[str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self._current_row = []
        elif tag in {"td", "th"}:
            self._in_cell = True
            self._current_text = []

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._in_cell:
            self._current_row.append(" ".join("".join(self._current_text).split()))
            self._in_cell = False
        elif tag == "tr" and self._current_row:
            self.rows.append(self._current_row)

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._current_text.append(data)


class OcrResultNormalizer:
    def normalize(self, raw_ocr_result: Any) -> list[NormalizedOcrRow]:
        rows: list[NormalizedOcrRow] = []
        if not isinstance(raw_ocr_result, list):
            return rows

        for page_index, page_result in enumerate(raw_ocr_result, start=1):
            if not isinstance(page_result, dict):
                continue
            page_result = self._normalize_page_result(page_result)
            source_page = page_result.get("source_page")
            normalized_page_index = source_page if isinstance(source_page, int) and source_page > 0 else page_index

            page_rows_start = len(rows)
            parsing_items = page_result.get("parsing_res_list", [])
            row_index = 0
            seen_table_html: set[str] = set()
            if isinstance(parsing_items, list):
                for item in parsing_items:
                    if not isinstance(item, dict):
                        continue
                    content = item.get("content")
                    if content is None:
                        content = item.get("block_content")
                    if not isinstance(content, str):
                        continue

                    stripped_content = content.lstrip().lower()
                    if stripped_content.startswith("<html") or stripped_content.startswith("<table"):
                        if content in seen_table_html:
                            continue
                        seen_table_html.add(content)
                        table_rows = self._parse_html_rows(content)
                        for cells in table_rows:
                            text = " | ".join(cell for cell in cells if cell)
                            rows.append(
                                NormalizedOcrRow(
                                    page=normalized_page_index,
                                    row_index=row_index,
                                    source_kind="table_html",
                                    text=text,
                                    cells=list(cells),
                                )
                            )
                            row_index += 1
                        continue

                    for line in content.splitlines():
                        normalized_line = " ".join(line.split())
                        if not normalized_line:
                            continue
                        rows.append(
                            NormalizedOcrRow(
                                page=normalized_page_index,
                                row_index=row_index,
                                source_kind="text_block",
                                text=normalized_line,
                                cells=[normalized_line],
                            )
                        )
                        row_index += 1

            table_items = page_result.get("table_res_list", [])
            if isinstance(table_items, list):
                for item in table_items:
                    if not isinstance(item, dict):
                        continue
                    html = item.get("pred_html")
                    if not isinstance(html, str) or not html.strip() or html in seen_table_html:
                        continue
                    seen_table_html.add(html)
                    table_rows = self._parse_html_rows(html)
                    for cells in table_rows:
                        text = " | ".join(cell for cell in cells if cell)
                        rows.append(
                            NormalizedOcrRow(
                                page=normalized_page_index,
                                row_index=row_index,
                                source_kind="table_html",
                                text=text,
                                cells=list(cells),
                            )
                        )
                        row_index += 1

            layout_rows = self._parse_ocr_layout_rows(
                page_result.get("ocr_layout"),
                page=normalized_page_index,
                row_index_start=row_index,
            )
            if layout_rows:
                rows.extend(layout_rows)
                continue

            overall = page_result.get("overall_ocr_res", {})
            rec_texts = overall.get("rec_texts", []) if isinstance(overall, dict) else []
            if (not isinstance(rec_texts, list) or not rec_texts) and isinstance(page_result.get("rec_texts"), list):
                rec_texts = page_result.get("rec_texts", [])
            if not isinstance(rec_texts, list):
                continue

            rec_boxes = self._parse_rec_boxes(overall.get("rec_boxes") if isinstance(overall, dict) else None)
            if not rec_boxes:
                rec_boxes = self._parse_rec_boxes(overall.get("rec_polys") if isinstance(overall, dict) else None)
            if not rec_boxes:
                rec_boxes = self._parse_rec_boxes(page_result.get("rec_boxes"))
            if not rec_boxes:
                rec_boxes = self._parse_rec_boxes(page_result.get("rec_polys"))
            structured_existing_texts = {
                row.text
                for row in rows[page_rows_start:]
                if row.page == normalized_page_index and row.source_kind != "rec_text"
            }
            for item_index, item in enumerate(rec_texts):
                normalized_line = " ".join(str(item).split())
                if not normalized_line:
                    continue
                bbox = rec_boxes[item_index] if item_index < len(rec_boxes) else None
                if normalized_line in structured_existing_texts and not bbox:
                    continue
                rows.append(
                    NormalizedOcrRow(
                        page=normalized_page_index,
                        row_index=row_index,
                    source_kind="rec_text",
                    text=normalized_line,
                    cells=[normalized_line],
                    bbox=bbox,
                )
                )
                row_index += 1

        return rows

    def _normalize_page_result(self, page_result: dict[str, Any]) -> dict[str, Any]:
        pruned_result = page_result.get("prunedResult")
        if not isinstance(pruned_result, dict):
            return page_result

        pruned_overall = pruned_result.get("overall_ocr_res")
        if not isinstance(pruned_overall, dict):
            pruned_overall = pruned_result

        compact_page: dict[str, Any] = {
            "source_page": page_result.get("source_page"),
            "profile_key": page_result.get("profile_key"),
            "ocr_engine": page_result.get("ocr_engine"),
            "overall_ocr_res": {
                "rec_texts": pruned_overall.get("rec_texts", []),
                "rec_boxes": pruned_overall.get("rec_boxes", []),
                "rec_polys": pruned_overall.get("rec_polys", []),
                "dt_polys": pruned_overall.get("dt_polys", []),
                "rec_scores": pruned_overall.get("rec_scores", []),
            },
            "ocr_layout": page_result.get("ocr_layout"),
            "parsing_res_list": self._compact_pruned_parsing_res_list(
                pruned_result.get("parsing_res_list", []),
            ),
            "table_res_list": self._compact_pruned_table_res_list(
                pruned_result.get("table_res_list", []),
            ),
        }
        technical_metadata: dict[str, Any] = {}
        for key in (
            "model_settings",
            "text_det_params",
            "text_rec_score_thresh",
            "text_type",
        ):
            if key in pruned_overall:
                technical_metadata[key] = pruned_overall[key]
            elif key in pruned_result:
                technical_metadata[key] = pruned_result[key]
        if technical_metadata:
            compact_page["technical_metadata"] = technical_metadata
        return compact_page

    def _parse_ocr_layout_rows(
        self,
        layout: Any,
        *,
        page: int,
        row_index_start: int,
    ) -> list[NormalizedOcrRow]:
        if not isinstance(layout, dict):
            return []
        tokens = layout.get("tokens")
        if not isinstance(tokens, list):
            return []

        rows: list[NormalizedOcrRow] = []
        row_index = row_index_start
        for token in tokens:
            if not isinstance(token, dict):
                continue
            normalized_line = " ".join(str(token.get("text") or "").split())
            if not normalized_line:
                continue
            polygon = self._parse_polygon(token.get("rec_poly"))
            detection_polygon = self._parse_polygon(token.get("dt_poly"))
            bbox = self._parse_box(token.get("bbox"))
            if bbox is None and polygon:
                bbox = self._bbox_from_polygon(polygon)
            if bbox is None and detection_polygon:
                bbox = self._bbox_from_polygon(detection_polygon)
            rows.append(
                NormalizedOcrRow(
                    page=page,
                    row_index=row_index,
                    source_kind="rec_text",
                    text=normalized_line,
                    cells=[normalized_line],
                    bbox=bbox,
                    polygon=polygon,
                    detection_polygon=detection_polygon,
                    score=self._parse_score(token.get("score")),
                )
            )
            row_index += 1
        return rows

    def _compact_pruned_parsing_res_list(self, raw_items: Any) -> list[dict[str, Any]]:
        if not isinstance(raw_items, list):
            return []
        items: list[dict[str, Any]] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            content = item.get("content")
            if content is None:
                content = item.get("block_content")
            if isinstance(content, str):
                items.append({"content": content})
        return items

    def _compact_pruned_table_res_list(self, raw_items: Any) -> list[dict[str, Any]]:
        if not isinstance(raw_items, list):
            return []
        items: list[dict[str, Any]] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            pred_html = item.get("pred_html")
            if isinstance(pred_html, str):
                items.append({"pred_html": pred_html})
        return items

    def _parse_html_rows(self, html: str) -> list[list[str]]:
        parser = _HtmlTableParser()
        parser.feed(html)
        return parser.rows

    def _parse_rec_boxes(self, raw_boxes: Any) -> list[list[float]]:
        if isinstance(raw_boxes, str):
            try:
                raw_boxes = ast.literal_eval(raw_boxes)
            except (SyntaxError, ValueError):
                return []

        if not isinstance(raw_boxes, list):
            return []

        boxes: list[list[float]] = []
        for item in raw_boxes:
            if isinstance(item, str):
                try:
                    item = ast.literal_eval(item)
                except (SyntaxError, ValueError):
                    boxes.append([])
                    continue
            if not isinstance(item, list) or len(item) != 4:
                boxes.append([])
                continue
            if all(isinstance(point, list) and len(point) >= 2 for point in item):
                try:
                    xs = [float(point[0]) for point in item]
                    ys = [float(point[1]) for point in item]
                    boxes.append([min(xs), min(ys), max(xs), max(ys)])
                except (TypeError, ValueError):
                    boxes.append([])
                continue
            try:
                boxes.append([float(value) for value in item])
            except (TypeError, ValueError):
                boxes.append([])
        return boxes

    def _parse_box(self, raw_box: Any) -> list[float] | None:
        boxes = self._parse_rec_boxes([raw_box])
        if not boxes or not boxes[0]:
            return None
        return boxes[0]

    def _parse_polygon(self, raw_polygon: Any) -> list[list[float]] | None:
        if isinstance(raw_polygon, str):
            try:
                raw_polygon = ast.literal_eval(raw_polygon)
            except (SyntaxError, ValueError):
                return None
        if not isinstance(raw_polygon, list) or len(raw_polygon) != 4:
            return None
        if not all(isinstance(point, list) and len(point) >= 2 for point in raw_polygon):
            return None
        points: list[list[float]] = []
        try:
            for point in raw_polygon:
                points.append([float(point[0]), float(point[1])])
        except (TypeError, ValueError):
            return None
        return points

    def _bbox_from_polygon(self, polygon: list[list[float]]) -> list[float]:
        xs = [point[0] for point in polygon]
        ys = [point[1] for point in polygon]
        return [min(xs), min(ys), max(xs), max(ys)]

    def _parse_score(self, raw_score: Any) -> float | None:
        if raw_score is None or isinstance(raw_score, bool):
            return None
        try:
            return float(raw_score)
        except (TypeError, ValueError):
            return None
