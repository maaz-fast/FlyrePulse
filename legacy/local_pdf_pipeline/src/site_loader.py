"""
Dynamic Target Website Loader & Template Generator
Reads target URLs from config/target_websites.xlsx (or .txt / .json fallback)
so non-technical users can easily add or remove websites without editing code.
"""

import json
from pathlib import Path
from typing import List, Dict, Any, Optional

import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill, Alignment

from config.settings import TARGET_SITES_EXCEL, TARGET_SITES_TXT, TARGET_SITES_JSON


DEFAULT_EXCEL_ROWS = [
    {
        "Enabled": "Yes",
        "Site Name": "BIGmart (ClicFlyer Abu Dhabi)",
        "URL": "https://clicflyer.com/shoppers/en/united-arab-emirates/abu-dhabi/retailers/bigmart-2353",
        "Retailer Filter": "",
        "Max Retailers": None,
        "Max Flyers": 2,
        "Currency": "AED",
        "Download Selector": "",
        "Notes": "Example single-retailer ClicFlyer URL (active flyers)",
    },
    {
        "Enabled": "No",
        "Site Name": "Carrefour Hyper (ClicFlyer Abu Dhabi)",
        "URL": "https://clicflyer.com/shoppers/en/united-arab-emirates/abu-dhabi/retailers/carrefour-hyper-1049",
        "Retailer Filter": "",
        "Max Retailers": None,
        "Max Flyers": 2,
        "Currency": "AED",
        "Download Selector": "",
        "Notes": "Set Enabled=Yes to include Carrefour Hyper flyers",
    },
    {
        "Enabled": "No",
        "Site Name": "ClicFlyer Abu Dhabi Portal",
        "URL": "https://clicflyer.com/shoppers/en/united-arab-emirates/abu-dhabi/home",
        "Retailer Filter": "Lulu, Nesto, ADCOOP",
        "Max Retailers": 3,
        "Max Flyers": 2,
        "Currency": "AED",
        "Download Selector": "",
        "Notes": "Portal URL: filters retailers by name (or leave Retailer Filter blank + set Max Retailers)",
    },
]


def ensure_target_websites_excel(excel_path: Path = TARGET_SITES_EXCEL) -> Path:
    """Creates a formatted config/target_websites.xlsx template if it does not exist."""
    excel_path = Path(excel_path)
    if excel_path.exists():
        return excel_path

    excel_path.parent.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(DEFAULT_EXCEL_ROWS)
    with pd.ExcelWriter(excel_path, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="Websites", index=False)

    wb = load_workbook(excel_path)
    ws = wb["Websites"]
    header_fill = PatternFill(start_color="1F497D", end_color="1F497D", fill_type="solid")
    header_font = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")

    for col_idx in range(1, ws.max_column + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    widths = {
        "A": 12,
        "B": 34,
        "C": 78,
        "D": 26,
        "E": 15,
        "F": 12,
        "G": 12,
        "H": 22,
        "I": 52,
    }
    for col_letter, width in widths.items():
        ws.column_dimensions[col_letter].width = width
    ws.row_dimensions[1].height = 26
    wb.save(excel_path)
    return excel_path


def _parse_int(val: Any) -> Optional[int]:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    text = str(val).strip()
    if not text:
        return None
    try:
        parsed = int(float(text))
        return parsed if parsed > 0 else None
    except ValueError:
        return None


def _is_enabled(val: Any) -> bool:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return True
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in {"yes", "y", "true", "1", "enabled", "active"}


def load_target_sites(
    excel_path: Path = TARGET_SITES_EXCEL,
    txt_path: Path = TARGET_SITES_TXT,
    json_path: Path = TARGET_SITES_JSON,
) -> List[Dict[str, Any]]:
    """
    Loads active target sites.
    Priority:
      1. config/target_websites.xlsx (auto-created if missing)
      2. config/target_websites.txt (optional simple line-by-line URL list)
      3. config/sites_config.json (legacy fallback)
    """
    excel_path = Path(excel_path)
    if not excel_path.exists() and not Path(txt_path).exists():
        ensure_target_websites_excel(excel_path)

    sites: List[Dict[str, Any]] = []

    if excel_path.exists():
        df = pd.read_excel(excel_path)
        for idx, row in df.iterrows():
            url = str(row.get("URL", "") or "").strip()
            if not url or url.lower() == "nan" or not _is_enabled(row.get("Enabled")):
                continue

            name = str(row.get("Site Name", "") or "").strip()
            if not name or name.lower() == "nan":
                name = f"Site_{idx + 1}"

            retailer_filter_raw = str(row.get("Retailer Filter", "") or "").strip()
            if retailer_filter_raw.lower() == "nan":
                retailer_filter_raw = ""
            retailer_filters = [x.strip() for x in retailer_filter_raw.split(",") if x.strip()]

            currency = str(row.get("Currency", "AED") or "AED").strip()
            if not currency or currency.lower() == "nan":
                currency = "AED"

            selector = str(row.get("Download Selector", "") or "").strip()
            if selector.lower() == "nan":
                selector = ""

            sites.append({
                "site_id": f"excel_row_{idx + 2}",
                "name": name,
                "url": url,
                "retailer_filter": retailer_filters,
                "max_retailers": _parse_int(row.get("Max Retailers")),
                "max_flyers": _parse_int(row.get("Max Flyers")),
                "currency": currency,
                "download_selector": selector,
            })
        return sites

    if Path(txt_path).exists():
        for idx, line in enumerate(Path(txt_path).read_text(encoding="utf-8").splitlines(), start=1):
            clean = line.strip()
            if not clean or clean.startswith("#"):
                continue
            sites.append({
                "site_id": f"txt_line_{idx}",
                "name": f"Target_{idx}",
                "url": clean,
                "retailer_filter": [],
                "max_retailers": None,
                "max_flyers": None,
                "currency": "AED",
                "download_selector": "",
            })
        return sites

    if Path(json_path).exists():
        data = json.loads(Path(json_path).read_text(encoding="utf-8"))
        for item in data.get("target_sites", []):
            if item.get("enabled") and item.get("url"):
                sites.append({
                    "site_id": item.get("site_id", "site"),
                    "name": item.get("name", "Unknown Site"),
                    "url": item["url"],
                    "retailer_filter": item.get("retailer_filter", []),
                    "max_retailers": item.get("max_retailers"),
                    "max_flyers": item.get("max_flyers"),
                    "currency": item.get("currency", "AED"),
                    "download_selector": item.get("download_selector", ""),
                })

    return sites
