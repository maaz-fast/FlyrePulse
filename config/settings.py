from pathlib import Path

# Base Paths
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
RAW_PDF_DIR = DATA_DIR / "raw"
ARCHIVE_DIR = DATA_DIR / "archive"
PROCESSED_DIR = DATA_DIR / "processed"
CONFIG_DIR = BASE_DIR / "config"

# Target Websites Configuration (Excel primary, TXT/JSON optional fallback)
TARGET_SITES_EXCEL = CONFIG_DIR / "target_websites.xlsx"
TARGET_SITES_TXT = CONFIG_DIR / "target_websites.txt"
TARGET_SITES_JSON = CONFIG_DIR / "sites_config.json"

# Processed Flyer Registry (prevents duplicate downloads/extractions across runs)
PROCESSED_HISTORY_PATH = PROCESSED_DIR / "processed_flyers.json"

# Master Excel Configuration
MASTER_EXCEL_PATH = PROCESSED_DIR / "Master_Catalog.xlsx"
EXCEL_COLUMNS = [
    "Run Date",
    "Session",
    "Source File",
    "Page",
    "Product Name",
    "Pack Size / Unit",
    "Price",
    "Currency",
    "Promo Validity",
    "Extraction Method",
    "Source Site",
    "Extracted At",
    "Source Link",
]

# ---------------------------------------------------------------------------
# CI / GitHub Actions contract (PM-approved exact columns)
# ---------------------------------------------------------------------------
CI_EXCEL_COLUMNS = [
    "Page",
    "Product Name",
    "Pack Size / Unit",
    "Price",
    "Currency",
    "Promo Validity",
    "Source Site",
    "Extracted At",
    "Emirates",
    "Link",
]

DEFAULT_EMIRATE = "Abu Dhabi"
DEFAULT_PAGE = "1"
DEFAULT_CURRENCY = "AED"
NO_EXPIRY_TEXT = "No expiry available for this product"

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 587

WEBSITE_LINKS_PATH = CONFIG_DIR / "website_links.json"
CI_OUTPUT_DIR = PROCESSED_DIR
CI_CACHE_PATH = DATA_DIR / "cache" / "ocr_cache.json"
DEFAULT_MAX_LISTING_PAGES = 100

# Ensure required directories exist
for folder in [RAW_PDF_DIR, ARCHIVE_DIR, PROCESSED_DIR, CONFIG_DIR]:
    folder.mkdir(parents=True, exist_ok=True)
