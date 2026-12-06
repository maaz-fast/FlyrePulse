# Legacy local PDF pipeline

This folder is the archived version of the original FlyerPulse workflow:

- download publication PDFs
- archive raw files
- extract with PyMuPDF / RapidOCR
- append into a local master workbook

It is kept for reference only. The active GitHub Actions workflow uses `run_ci.py`, `src/web_scraper.py`, `src/excel_exporter_ci.py`, and `src/notifier.py` at the repository root instead.
