"""
Master Excel Exporter
Creates and maintains the formatted Master Excel Workbook (.xlsx)
with separate tabs for Master Catalog, Sample PDF, and Today's Work.
Supports incremental appending, deduplication, header styling, and currency formatting.
"""

import datetime
from pathlib import Path
from typing import List, Dict, Any

import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

from config.settings import EXCEL_COLUMNS


class MasterExcelExporter:
    def __init__(self, excel_path: Path):
        self.excel_path = Path(excel_path)
        self.excel_path.parent.mkdir(parents=True, exist_ok=True)

    def export_records(
        self,
        records: List[Dict[str, Any]],
        session_label: str = "Morning Run",
        deduplicate: bool = True,
        apply_style: bool = True,
    ) -> Path:
        """
        Exports or appends records to the Master Excel workbook with organized tabs:
          - Master Catalog (all rows)
          - Lulu (all Lulu rows)
          - Sample PDF (rows from Sample.pdf)
          - Today_<YYYY-MM-DD> (all non-sample rows from today's run date)
        """
        date_str = datetime.datetime.now().strftime("%Y-%m-%d")
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        if self.excel_path.exists():
            try:
                df_existing = pd.read_excel(self.excel_path, sheet_name="Master Catalog")
            except Exception:
                df_existing = pd.DataFrame(columns=EXCEL_COLUMNS)
        else:
            df_existing = pd.DataFrame(columns=EXCEL_COLUMNS)

        if records:
            df_new = pd.DataFrame(records)
            if "Run Date" not in df_new.columns:
                df_new.insert(0, "Run Date", date_str)
            if "Session" not in df_new.columns:
                df_new.insert(1, "Session", session_label)
            if "Extracted At" not in df_new.columns:
                df_new["Extracted At"] = now_str

            for col in EXCEL_COLUMNS:
                if col not in df_new.columns:
                    df_new[col] = ""
            ordered_cols = EXCEL_COLUMNS + [c for c in df_new.columns if c not in EXCEL_COLUMNS]
            df_new = df_new[ordered_cols]

            df_combined = pd.concat([df_existing, df_new], ignore_index=True) if not df_existing.empty else df_new
        else:
            df_combined = df_existing
            if df_combined.empty:
                print("[!] No records to export.")
                return self.excel_path

        for col in EXCEL_COLUMNS:
            if col not in df_combined.columns:
                df_combined[col] = ""
        ordered_cols = EXCEL_COLUMNS + [c for c in df_combined.columns if c not in EXCEL_COLUMNS]
        df_combined = df_combined[ordered_cols]

        if deduplicate and not df_combined.empty:
            dedup_cols = [
                c
                for c in ["Source Site", "Source File", "Page", "Product Name", "Price"]
                if c in df_combined.columns
            ]
            if dedup_cols:
                before = len(df_combined)
                df_combined = df_combined.drop_duplicates(subset=dedup_cols, keep="first")
                removed = before - len(df_combined)
                if removed:
                    print(f"[i] Deduplicated {removed} existing row(s).")

        # Build dedicated views
        source_file_series = df_combined["Source File"].astype(str) if "Source File" in df_combined.columns else pd.Series("", index=df_combined.index)
        source_site_series = df_combined["Source Site"].astype(str) if "Source Site" in df_combined.columns else pd.Series("", index=df_combined.index)
        run_date_series = df_combined["Run Date"].astype(str) if "Run Date" in df_combined.columns else pd.Series("", index=df_combined.index)

        df_lulu = df_combined[source_site_series.str.contains("lulu", case=False, na=False)].copy()
        df_sample = df_combined[source_file_series == "Sample.pdf"].copy()
        today_tab_name = f"Today_{date_str}"
        df_today = df_combined[(run_date_series.str.startswith(date_str)) & (source_file_series != "Sample.pdf")].copy()

        # Preserve any earlier dated Today_* sheets if present
        reserved_lower = {"master catalog", "lulu", "sample pdf", today_tab_name.lower()}
        other_sheets: Dict[str, pd.DataFrame] = {}
        if self.excel_path.exists():
            try:
                xl = pd.ExcelFile(self.excel_path)
                for sheet in xl.sheet_names:
                    if sheet.lower() not in reserved_lower:
                        other_sheets[sheet] = pd.read_excel(self.excel_path, sheet_name=sheet)
            except Exception:
                pass

        with pd.ExcelWriter(self.excel_path, engine="openpyxl") as writer:
            df_combined.to_excel(writer, sheet_name="Master Catalog", index=False)
            df_lulu.to_excel(writer, sheet_name="Lulu", index=False)
            df_sample.to_excel(writer, sheet_name="Sample PDF", index=False)
            df_today.to_excel(writer, sheet_name=today_tab_name, index=False)
            for s_name, s_df in other_sheets.items():
                s_df.to_excel(writer, sheet_name=s_name[:31], index=False)

        if apply_style:
            self._apply_styling()
        print(
            f"[OK] Saved {len(df_combined)} Master | {len(df_lulu)} Lulu | {len(df_sample)} Sample PDF | "
            f"{len(df_today)} {today_tab_name} rows -> {self.excel_path}",
            flush=True,
        )
        return self.excel_path

    def _apply_styling(self):
        """Applies clean enterprise formatting across all tabs in the workbook."""
        wb = load_workbook(self.excel_path)

        header_fill = PatternFill(start_color="1F497D", end_color="1F497D", fill_type="solid")
        header_font = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")
        regular_font = Font(name="Segoe UI", size=10)
        link_font = Font(name="Segoe UI", size=10, color="0563C1", underline="single")
        border_thin = Side(border_style="thin", color="D9D9D9")
        cell_border = Border(top=border_thin, left=border_thin, right=border_thin, bottom=border_thin)

        for ws in wb.worksheets:
            if ws.max_row < 1 or ws.max_column < 1:
                continue

            for col_num in range(1, ws.max_column + 1):
                cell = ws.cell(row=1, column=col_num)
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="center", vertical="center")

            for row in range(2, ws.max_row + 1):
                for col in range(1, ws.max_column + 1):
                    c = ws.cell(row=row, column=col)
                    c.font = regular_font
                    c.border = cell_border

                    col_name = str(ws.cell(row=1, column=col).value).lower()
                    if any(k in col_name for k in ["date", "session", "page", "currency", "validity"]):
                        c.alignment = Alignment(horizontal="center", vertical="center")
                    elif "price" in col_name:
                        c.alignment = Alignment(horizontal="right", vertical="center")
                        c.number_format = "#,##0.00"
                    elif "link" in col_name or "url" in col_name:
                        val_str = str(c.value or "").strip()
                        if val_str.startswith(("http://", "https://")):
                            c.hyperlink = val_str
                            c.font = link_font
                        c.alignment = Alignment(horizontal="left", vertical="center")

            for col in ws.columns:
                max_len = max(len(str(cell.value or "")) for cell in col)
                col_letter = get_column_letter(col[0].column)
                ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 55)

            ws.row_dimensions[1].height = 28
            ws.freeze_panes = "A2"

        wb.save(self.excel_path)
