# FlyerPulse

Automated twice-daily extraction of active offers from six Abu Dhabi websites. The pipeline runs in GitHub Actions, generates a fresh Excel workbook, and emails it through Gmail SMTP.

## Folder structure

```text
FlyerPulse/
├── .github/
│   └── workflows/
│       └── flyerpulse.yml          # Cron + manual trigger, email, artifact upload
├── config/
│   ├── settings.py                 # Active CI constants + exact column contract
│   └── website_links.json          # The 6 target websites
├── docs/
│   └── reference/
│       ├── architecture_diagram.png
│       └── requirements_audio/     # Original PM voice notes
├── src/
│   ├── __init__.py
│   ├── web_scraper.py              # Direct page/catalog scraping + in-memory OCR
│   ├── excel_exporter_ci.py        # Fresh Excel with exact PM columns
│   └── notifier.py                 # Gmail SMTP sender
├── legacy/
│   └── local_pdf_pipeline/         # Archived PDF-download/OCR version
│       ├── config/
│       ├── samples/
│       ├── src/
│       └── run_extraction.py
├── run_ci.py                       # CI entry point
├── requirements.txt
├── .gitignore
└── README.md
```

## Schedule

GitHub cron is UTC:

```yaml
cron: '0 2,14 * * *'
```

That equals **06:00 and 18:00 Asia/Dubai**. A manual **Run workflow** button is also enabled.

## Required GitHub secrets

Add these under **Settings → Secrets and variables → Actions**:

| Secret | Value |
|---|---|
| `SMTP_USER` | Gmail address |
| `SMTP_PASS` | Gmail App Password |
| `MAIL_TO` | Owner/main recipient email address (comma-separated for multiple) |
| `MAIL_CC` | Optional extra CC recipient(s), comma-separated |
| `MAIL_PRIMARY` | Optional primary `To` override; when set, `MAIL_TO` stays on CC |

## Flow

1. Scheduler triggers the workflow at 06:00 / 18:00 GST.
2. Runner installs Python dependencies and Playwright Chromium.
3. `run_ci.py` loads the 6 URLs from `config/website_links.json`.
4. `src/web_scraper.py` follows listing pagination, discovers all active catalog/offer pages, and OCRs every online page image in memory.
5. Expired records are eliminated. Records with no expiry are kept and marked.
6. OCR results are cached in `data/cache/ocr_cache.json` so a rerun does not repeat expensive work.
7. `src/excel_exporter_ci.py` writes a fresh workbook.
8. The workbook is uploaded as an artifact and emailed via `email_report.py` using the clean summary template in `src/email_template.py`.
9. The email includes website coverage plus the reason for any skipped, timed-out, or degraded site. Each shard writes a `*_SITE_STATS.json` sidecar for this summary.

No publication PDF is downloaded or archived.

### Modes

| Mode | Command | Behavior |
|---|---|---|
| Full | `python run_ci.py --full` | All active catalogs and page images; listing pages capped by `MAX_LISTING_PAGES` |
| Complete | `python run_ci.py --full --max-listing-pages 0` | No listing-page cap; complete crawl of all discovered active pages |
| Quick | `python run_ci.py` | First listing page, 3 catalogs, 5 page images per catalog |

`--max-listing-pages 0` disables the listing-page cap. Catalog and image caps are already disabled by `--full`.

Manual runs can choose `full` or `quick` from the Actions input. The workflow timeout is 360 minutes.

### Parallelism

Sites run in parallel, and page images are fetched/OCRed in parallel:

| Flag | Env | Default | Meaning |
|---|---|---:|---|
| `--site-workers` | `SITE_WORKERS` | 6 | Sites scraped at the same time |
| `--workers` | `OCR_WORKERS` | 4 | OCR worker processes |
| `--fetch-workers` | `FETCH_WORKERS` | 8 | Image fetch threads per site |

Duplicate image URLs are skipped globally, and OCR results are cached by URL and image hash.

A `*_PARTIAL.xlsx` checkpoint is refreshed at least every 60 seconds and after each site. In CI, a separate `if: always()` step emails the newest Excel found, so a failure or timeout still delivers whatever data was extracted.

## Parallel shards

CI splits catalogs across 4 matrix jobs with a stable URL hash:

```bash
python run_ci.py --full --site-shard 0 --shard-total 4
```

Every catalog belongs to exactly one shard, so there is no overlap and no missing catalog. `merge_shards.py` combines the shard workbooks into one final Excel. This cuts the slowest job from ~12h to ~3h.

ONNX Runtime is capped to one BLAS/OMP thread per OCR process (`OCR_THREADS=1`), and the OCR cache is saved every 10 new images. Both changes are lossless.

Each site has a hard 75-minute timeout (`SITE_TIMEOUT_MINUTES`). Sites run as daemon threads and the main loop **polls a result queue** every 2 seconds, so a hung site is marked `TIMEOUT` while the remaining sites still finish. Playwright browser launch is also bounded by the same request timeout.

The final workbook contains **unique offers only**: rows are normalised by product name, pack size, price and currency before de-duplication, so the same offer found on two different sites appears once. It has a single sheet, `Master Catalog`; there is no `Run Log` sheet. Exact column order is unchanged.

## Exact output columns

```text
Page
Product Name
Pack Size / Unit
Price
Currency
Promo Validity
Source Site
Extracted At
Emirates
Link
```

Missing expiry text: `No expiry available for this product`

## Local dry run

```powershell
# Quick test
python run_ci.py --no-email --max-catalogs 1 --max-pages 2

# Full active extraction (can take a long time)
python run_ci.py --full --no-email --max-listing-pages 5

# Complete crawl — no listing-page cap, more OCR workers
python run_ci.py --full --no-email --max-listing-pages 0 --workers 8 --site-workers 6

# Quick parallel test
python run_ci.py --no-email --max-catalogs 1 --max-pages 2 --workers 2 --site-workers 2
```

All write the same Excel format without sending email.

## Legacy pipeline

The original local PDF-download/archive/OCR implementation is preserved under `legacy/local_pdf_pipeline/`. It is not used by the GitHub Actions workflow.
