"""
FlyerPulse Pipeline Runner Script
By default runs the full pipeline:
  - Reads enabled URLs from config/target_websites.xlsx
  - Downloads new flyers (e.g. ClicFlyer) into data/raw/
  - Extracts product/price records locally via PyMuPDF + RapidOCR
  - Appends deduplicated results into data/processed/Master_Catalog.xlsx
  - Archives downloaded flyers into data/archive/

Use `--no-download` to run extraction only on local PDFs in data/raw/.
"""

import sys
from pathlib import Path

# Add project root to sys.path
BASE_DIR = Path(__file__).resolve().parent
sys.path.append(str(BASE_DIR))

from src.scheduler import run_pipeline

if __name__ == "__main__":
    no_download = "--no-download" in sys.argv
    label = "Local Extraction Run" if no_download else "Automated Web + OCR Run"
    print(f"[*] Starting pipeline ({label})...\n")
    run_pipeline(session_name=label, download=not no_download)
