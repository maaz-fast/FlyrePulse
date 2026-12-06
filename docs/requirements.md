# FlyerPulse — Requirements (from PM voice notes, 6 Dec 2026)

Status: **draft — pending PM confirmation of the open questions below**
Source: three WhatsApp voice notes placed in `docs/reference/requirements_audio/` on 6 Dec 2026.

| Recording | Length | Language | Topic |
|---|---:|---|---|
| `WhatsApp Audio 2026-12-06 at 12.33.19 PM.ogg` | 1:32 | Urdu | Business goal: competitive price benchmarking |
| `WhatsApp Audio 2026-12-06 at 12.33.19 PM (1).ogg` | 0:12 | Hindi | Check the evening run and its efficiency |
| `WhatsApp Audio 2026-12-06 at 12.33.19 PM (2).ogg` | 0:25 | Hindi | Product-name accuracy bug |

> Transcripts are machine-generated (Whisper). The wording below is a cleaned interpretation; if anything is ambiguous, the audio is the source of truth.

---

## 1. Business goal

Use the flyer data as the input for **comparative pricing of ADNOC Oasis products against offers published online** in Abu Dhabi.

The PM's store (Oasis) sells small, everyday items — chocolates, coffee beans, kitchen and daily-use utensils, oil — and its prices are currently a little higher than the outside market. The purpose of the extraction is to measure **how much more expensive Oasis is, per product**, so the business can decide what percentage adjustment is needed to stay competitive.

Implication: the deliverable is not just "a list of offers". It must be **accurate, product-level data that can be matched across stores and compared on price**.

## 2. What the PM said

### Note 1 — business goal (92 s)
- The end goal is an AI-based activity: people publish offers online, and we want to compare our Oasis products with those offers.
- AI must be able to isolate **small/specific products** (chocolates, coffee beans, kitchen items, utensils, oil), not just broad categories.
- We need to understand what percentage we are above the external market.
- The more accurate the extracted data, the better the result — accuracy is the priority.
- The last generated file "looks a bit off" compared to the previous one.

### Note 2 — check the evening run (12 s)
- Check the records from the evening run.
- Report the **maximum efficiency** achievable.
- If it can be improved, say so.

### Note 3 — product-name accuracy (25 s)
- Some line items do not contain the actual product name.
- Instead they contain what looks like **four words taken from the start or the end** of the real title.
- Those line items can be found by inspecting the data.
- If those line items are skipped (or completed/corrected), the data becomes accurate.

## 3. Requirements

### R1 — Product name must be a real product title (priority: blocker)
Each exported row must carry the full product title as printed on the flyer, including brand and variant.
- A `Product Name` that is only a marketing/UI fragment is invalid: `SUPERDEAL`, `save`, `DEALS`, `tabby`, `FRESH`, `DAYS`, `ONLY`, `SAVINGS`, `BEST`, date strings such as `2-6DECEMBER`, etc.
- Truncated fragments (first/last few words of a longer title) are invalid.
- Rows that cannot produce a valid product name must be **excluded or explicitly flagged**, not silently exported. (PM allows both "skip" and "complete" — to be confirmed.)

### R2 — Product-level granularity
Rows must represent individual SKUs, with:
- brand + product + variant in `Product Name`
- pack size / unit in `Pack Size / Unit`
- price and currency in `Price` / `Currency`

### R3 — Comparable product identity
The same product found on different sites must normalise to the same comparison key (brand + product + size + unit) so prices can be compared. De-duplication must not merge different products that share a generic word.

### R4 — Complete site coverage and transparency
- All configured sites must appear in the output, including `Promotions.ae`.
- The email/report must state, per site, rows produced and the reason for any site that is skipped or degraded.

### R5 — Promo validity
When a flyer shows a validity period, record it in `Promo Validity`. "No expiry available for this product" is acceptable only when the flyer genuinely shows none.

### R6 — Run efficiency reporting
Report per run: start/end time, duration per site/shard, rows produced, and sites timed out or skipped — so "maximum efficiency" and improvements can be assessed.

### R7 — Output contract
Keep the agreed 10-column single-sheet workbook:
`Page`, `Product Name`, `Pack Size / Unit`, `Price`, `Currency`, `Promo Validity`, `Source Site`, `Extracted At`, `Emirates`, `Link`.

## 4. Current data quality (baseline: `FlyerPulse_FINAL.xlsx`, run #16, 5 Dec 2026)

Measured on the file the PM reviewed (26,744 rows):

| Check | Result |
|---|---|
| Sites present | 5 of 6 — **Promotions.ae missing (0 rows)** |
| Rows per site | D4D Online 23,468 · WowDeals 2,344 · LeafletStore 755 · ClicFlyer 172 · ShoppingInformer 5 |
| Product names | **73% single-word** (19,639 rows); **63% ≤10 chars**; median length 8 |
| Worst name values | `SUPERDEAL` 81×, `save` 67×, `DEALS` 54×, `tabby` 52×, `MILK` 48×, `FRESH` 45×, `2-6DECEMBER` 29× |
| Pack Size / Unit | blank in 23,989 rows (**89.7%**) |
| Promo Validity | "No expiry available" in 26,581 rows (**99.4%**) |
| Links | 376 distinct URLs for 26,744 rows (catalog-level, not product-level) |
| Price sanity | 126 rows above 10,000 AED (e.g. 97,154) — likely OCR misreads |
| Exact duplicates | 0 on `Product Name + Site + Price + Pack` |

This confirms the PM's note: the product-name problem is the main blocker for the pricing goal.

## 5. Proposed approach

1. **Capture the full title** from the catalog page structure rather than the nearest text block, and strip UI chrome before building the name.
2. **Add a product-name validator** with a stop-word/marketing lexicon (`save`, `deal`, `deals`, `superdeal`, `tabby`, `only`, `days`, `best`, `fresh`, `label`, date patterns, etc.), minimum length and word-count rules, and digit/unit sanity checks.
3. **Split brand / variant / size** into `Product Name` and `Pack Size / Unit` instead of leaving the size blank.
4. **Quality gate before export**: drop or flag invalid rows, write a QC sidecar (counts by reason), and include it in the email summary.
5. **Fix Promotions.ae** (currently zero rows) or record it explicitly as skipped with a reason.
6. **Investigate price outliers** > 10,000 AED as OCR/decimal-point errors.

## 6. Acceptance criteria (proposed)

- 0 rows whose `Product Name` is only a stop-word/fragment or a date.
- A manual sample of 200 random rows: ≥90% clearly identify a purchasable product.
- Every exported row is comparable: name + pack size present whenever the flyer shows them.
- All 6 sites appear, or are listed as skipped with a reason in the email.
- Run report shows per-site duration and counts.

## 7. Open questions for the PM

1. **Skip or fix?** For rows where the product name can't be recovered, should we drop the row or keep it with a "name unavailable" flag?
2. **Oasis reference list:** do we have the ADNOC Oasis SKU/product list (with pack sizes) to benchmark against, or should matching be inferred from the flyers only?
3. **Comparison output:** is the expected deliverable the current Excel, or an additional price-comparison sheet (our price vs market price vs % difference)?
4. **Promotions.ae:** is it still required? It produced 0 rows.
5. **Thresholds:** are the proposed acceptance criteria acceptable, or should specific accuracy percentages be set?

## 8. Implementation status (6 Dec 2026)

### Root causes found

1. **Catalog discovery returned the listing page itself.** On WowDeals the Abu Dhabi landing page was treated as a "catalog", so the pipeline OCR'd navigation and cover images instead of flyer pages.
2. **The image extractor read thumbnails, not pages.** WowDeals embeds the real pages in a JavaScript flipbook (`pages:[{src:".../1800x1800/1.jpg"}]`), while the `<img>` tags are 300×406 covers. D4D also exposed a 682×1000 `<source>` preview next to the 1023×1500 page.
3. **Names were paired with arbitrary nearby lines.** A price could borrow a banner, badge, store name or the tail of a neighbouring product, which produced the "four words from the start/end" fragments the PM reported.
4. **Currency detection matched letters inside words.** `D` in `BRAND` and `emi` in `Premium` were read as price markers.

### Changes made

- `src/web_scraper.py`
  - Catalog discovery now honours `<base href>`, excludes the listing page, pagination, `/go` links, and ShoppingInformer category hubs, extracts ShoppingInformer `catview('...')` catalog links, and ranks real detail URLs (`/catalogs/...`, `/offers/<id>`) first.
  - Full-resolution page images are taken from flipbook `pages:[...]` data when present; responsive `<source>` previews and cover/thumbnail images are skipped; the largest `srcset` candidate is used; direct image catalog URLs are supported.
  - Product names are built only from valid title lines in the same column, using whole-word noise matching, banner/badge/spec/date filters, pack-unit awareness (`= 6kg`, `400ml×2`, `Per Kg`, `IKG` → `1 kg`, `PKT` → `Per Pkt`), and a global one-title-per-price assignment.
  - Stacked "was/now" prices are ignored only when the lower price is genuinely lower; `stacked_prices_skipped` is reported.
  - Anchors require `score >= 0.62` (skipping Arabic-as-Latin OCR gibberish so the clean English title above/below is found), prefer clean lines (`>= 0.72`) over low-confidence lines, and reject screen-size/spec false prices and obvious OCR glitches (`*`, `#`, `..`, lower-case `.word`, leading `.`).
  - `scrape_site` tracks `started_at`, `ended_at`, and `duration_seconds` per site.
- `src/excel_exporter_ci.py`: duplicate detection now ignores spacing differences (`Afia Sunflower Oil` = `Afia SunflowerOil`).
- `run_ci.py`, `merge_shards.py`, `email_report.py`, `src/email_template.py`: QC counters for stacked prices plus run/site start, end, and duration (R6) are reported per site/shard and in the summary/email; `merge_shards.py` skips `*_PARTIAL.xlsx` when a shard's final workbook exists.
- `.github/workflows/flyerpulse.yml`: `extract` job `timeout-minutes` aligned to `360` (matching `README.md`) and `TZ: Asia/Dubai` added to workflow `env` (alongside the `0 2,14 * * *` UTC cron = 06:00 / 18:00 GST).
- The 10-column workbook contract is unchanged.

### Small live test (1 catalog × 2 pages per site)

Command: `python run_ci.py --no-email --max-catalogs 1 --max-pages 2 --workers 2 --fetch-workers 3 --site-workers 2 --site-timeout-minutes 8`

Result: **42 rows, 10 columns** (26/42 with `Pack Size / Unit` filled), produced from full-size pages in **5.4s** (cached OCR):

| Site | Rows | Sample names |
|---|---:|---|
| D4D Online | 11 | `L'Oreal Elvive Shampoo`, `LiptonHerbal InfusionTea 20TeabagsAssortedperpc`, `Brooke Bond Red Label Black Tea Masala Flavours400gm` |
| WowDeals | 24 | `CHICKENSHISHTAOUKMARINATEDIKG` (`1 kg`), `CHEESEDOUBLECREAM/KG` (`Per Kg`), `POMEGRANATEYEMEN/KG` (`Per Kg`) |
| ShoppingInformer | 4 | `Snake light battery-operated multicolor`, `LED decorative lanterns, black, white`, `Christmas hat` |
| LeafletStore | 2 | `Fresh Organi: SadmonFilet, Per Kg, Norway` (`Per Kg`) |
| ClicFlyer | 1 | `ARIEL Skg +1kg = 6kg` (`6kg`) |
| Promotions.ae | 0 | degraded — Playwright not installed in this local environment (returns HTTP 202 without browser JS) |

Before the fix, the same sample produced five WowDeals rows whose names were banners (`Selectmarket`, `ENJOYFREEHOMEDELIVERY`, `PROFIT Oesertfresh TROLLEY`, …) and 0 ShoppingInformer rows.

### Offline replay over the OCR cache

| Metric | Baseline (run #16) | After changes |
|---|---:|---:|
| Records | 26,744 | 870 (cache hash subset) |
| Single-word names | 73.0% | 47.8% |
| Badge/generic-only names | present | **0** |
| Pack size filled | 10.3% | 16.4% (61.9% on live sample) |
| Average name length | 8 chars (median) | 16.7 chars |

### Remaining known gaps

- Stylised flyer fonts and occasional unseparated dimensions/transliterations (e.g. `185×115 ogil/jl ula`) still produce minor OCR noise; the safest current behaviour is to keep readable items or drop below-threshold lines.
- A few one-word fragments survive when no clean alternative exists (e.g. `ELVIVE`, `HEIL`). They are real brand words, not marketing badges.
- `Promotions.ae` requires Playwright (already configured in `.github/workflows/flyerpulse.yml`, not installed in this local Windows environment).
- The full production CI run has **not** been triggered yet.
