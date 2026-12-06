"""Fresh Excel exporter for CI runs, using the PM-approved exact column contract."""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from config.settings import CI_EXCEL_COLUMNS


class CIExcelExporter:
    def __init__(self, columns: List[str] | None = None):
        self.columns = list(columns or CI_EXCEL_COLUMNS)

    @staticmethod
    def _normalise_text(value: Any) -> str:
        text = "" if pd.isna(value) else str(value)
        text = re.sub(r"[^0-9A-Za-z]+", " ", text.lower())
        return " ".join(text.split())

    @classmethod
    def _normalise_price(cls, value: Any) -> str:
        text = "" if pd.isna(value) else str(value)
        numbers = re.findall(r"\d+(?:[.,]\d+)?", text)
        if not numbers:
            return ""
        try:
            return f"{float(numbers[0].replace(',', '.')):.2f}"
        except ValueError:
            return cls._normalise_text(text)

    @classmethod
    def _name_key(cls, value: Any) -> str:
        """Spacing-insensitive name key: OCR often glues words together."""
        return cls._normalise_text(value).replace(" ", "")

    @classmethod
    def _dedupe(cls, df: pd.DataFrame) -> pd.DataFrame:
        """One row per unique product, even when the same product appears on two sites."""
        if df.empty:
            return df

        required = ("Product Name", "Pack Size / Unit", "Price", "Currency")
        if not all(col in df.columns for col in required):
            return df.drop_duplicates(keep="first").reset_index(drop=True)

        work = df.copy()
        work["_product_key"] = (
            work["Product Name"].map(cls._name_key)
            + "|"
            + work["Pack Size / Unit"].map(cls._normalise_text)
            + "|"
            + work["Price"].map(cls._normalise_price)
            + "|"
            + work["Currency"].map(cls._normalise_text)
        )
        work = work.drop_duplicates(subset=["_product_key"], keep="first")
        work = work.drop(columns=["_product_key"])
        return work.reset_index(drop=True)

    def export(
        self,
        records: List[Dict[str, Any]],
        stats: List[Dict[str, Any]],
        output_path: Path,
        session_label: str,
    ) -> Tuple[Path, int]:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        df = pd.DataFrame(records or [])
        for col in self.columns:
            if col not in df.columns:
                df[col] = ""
        df = self._dedupe(df[self.columns])

        # Status stats are still collected for progress logs, but the delivered
        # workbook intentionally contains only the clean Master Catalog sheet.
        _ = (stats, session_label)

        with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
            df.to_excel(writer, sheet_name="Master Catalog", index=False)

        try:
            self._style(output_path)
        except KeyboardInterrupt:
            print(
                "[warn] Styling interrupted; workbook was already written successfully.",
                flush=True,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] Styling skipped but workbook is valid: {exc}", flush=True)
        return output_path, len(df)

    def _style(self, path: Path) -> None:
        wb = load_workbook(path)
        header_fill = PatternFill("solid", fgColor="1F497D")
        header_font = Font(name="Arial", size=11, bold=True, color="FFFFFF")
        regular_font = Font(name="Arial", size=10)
        link_font = Font(name="Arial", size=10, color="0563C1", underline="single")
        thin = Side(style="thin", color="D9D9D9")
        border = Border(top=thin, left=thin, right=thin, bottom=thin)

        for ws in wb.worksheets:
            for cell in ws[1]:
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="center", vertical="center")
            ws.row_dimensions[1].height = 28

            headers = {str(c.value or "").strip(): c.column for c in ws[1]}
            for row in ws.iter_rows(min_row=2):
                for cell in row:
                    cell.font = regular_font
                    cell.border = border
                    cell.alignment = Alignment(vertical="top")
                    name = headers.get(str(ws.cell(row=1, column=cell.column).value or "").strip(), "")
                    if name == "Price" and isinstance(cell.value, (int, float)):
                        cell.number_format = "#,##0.00"
                        cell.alignment = Alignment(horizontal="right", vertical="top")
                    if name == "Link" and str(cell.value or "").startswith(("http://", "https://")):
                        cell.hyperlink = str(cell.value)
                        cell.font = link_font

            for col_cells in ws.columns:
                longest = max((len(str(c.value or "")) for c in col_cells), default=0)
                letter = get_column_letter(col_cells[0].column)
                ws.column_dimensions[letter].width = min(max(longest + 3, 12), 55)
            ws.freeze_panes = "A2"

        wb.save(path)
