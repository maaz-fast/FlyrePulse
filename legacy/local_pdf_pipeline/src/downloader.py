"""
Automated Web Downloader Module
Supports:
  1. ClicFlyer portals (city home / retailers directory / retailer page / flyer page)
     - Downloads flyer .webp pages and bundles each flyer into a multi-page local PDF.
  2. Direct PDF URLs
  3. Generic web pages containing PDF links (or custom selector)
Saves local PDFs + .meta.json sidecars into data/raw/ for extraction.
"""

import io
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Dict, Any, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse

import fitz  # PyMuPDF
import lxml.html as lh
from PIL import Image
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def slugify(value: str, max_len: int = 60) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", value.strip()).strip("_")
    return cleaned[:max_len] or "flyer"


class TargetSiteDownloader:
    def __init__(self, raw_dir: Path, archive_dir: Path, timeout: int = 25):
        self.raw_dir = Path(raw_dir)
        self.archive_dir = Path(archive_dir)
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.archive_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(DEFAULT_HEADERS)
        retry_cfg = Retry(total=3, backoff_factor=0.4, status_forcelist=[429, 500, 502, 503, 504])
        adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16, max_retries=retry_cfg)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

    # ------------------------------------------------------------------
    # Public Entry Points
    # ------------------------------------------------------------------
    def download_all(
        self,
        sites: List[Dict[str, Any]],
        session_tag: str,
        processed_keys: Optional[Set[str]] = None,
    ) -> List[Path]:
        """Downloads publications for all active configured sites."""
        processed_keys = processed_keys or set()
        downloaded: List[Path] = []
        for site in sites:
            files = self.download_site_publications(site, session_tag, processed_keys=processed_keys)
            downloaded.extend(files)
        return downloaded

    def download_site_publications(
        self,
        site_config: Dict[str, Any],
        session_tag: str,
        processed_keys: Optional[Set[str]] = None,
    ) -> List[Path]:
        """Routes a target URL to the appropriate site adapter."""
        processed_keys = processed_keys or set()
        site_name = site_config.get("name", "Unknown Site")
        url = (site_config.get("url") or "").strip()
        if not url:
            return []

        print(f"\n[*] Connecting to {site_name} ({url})...")

        if "clicflyer.com" in urlparse(url).netloc.lower():
            return self._handle_clicflyer(site_config, processed_keys)

        if url.lower().split("?")[0].endswith(".pdf"):
            return self._download_direct_pdf(url, site_config, processed_keys)

        return self._handle_generic_pdf_page(site_config, processed_keys)

    # ------------------------------------------------------------------
    # ClicFlyer Adapter
    # ------------------------------------------------------------------
    def _handle_clicflyer(
        self,
        site_config: Dict[str, Any],
        processed_keys: Set[str],
    ) -> List[Path]:
        url = site_config["url"].strip()
        path_lower = urlparse(url).path.lower()
        max_flyers = site_config.get("max_flyers")

        if "/flyers/" in path_lower:
            flyer_pdf = self._download_clicflyer_flyer(url, site_config, processed_keys)
            return [flyer_pdf] if flyer_pdf else []

        if "/retailers/" in path_lower:
            return self._download_clicflyer_retailer(url, site_config, processed_keys, max_flyers=max_flyers)

        # Portal / home / retailers directory URL
        return self._download_clicflyer_portal(url, site_config, processed_keys)

    def _download_clicflyer_portal(
        self,
        portal_url: str,
        site_config: Dict[str, Any],
        processed_keys: Set[str],
    ) -> List[Path]:
        # Prefer /retailers directory if given /home so all retailers are visible
        parsed = urlparse(portal_url)
        retailers_url = portal_url
        if parsed.path.rstrip("/").endswith("/home"):
            retailers_url = portal_url.rstrip("/")[:-5] + "/retailers"

        doc = self._fetch_html(retailers_url)
        if doc is None and retailers_url != portal_url:
            doc = self._fetch_html(portal_url)
        if doc is None:
            return []

        retailer_entries: List[Tuple[str, str]] = []
        seen_ids: Set[str] = set()

        for a in doc.xpath('//a[contains(@href, "/retailers/")]'):
            href = urljoin(retailers_url, (a.get("href") or "").strip())
            if "/retailers/" not in href or href.rstrip("/").endswith("/retailers"):
                continue

            card_text = " ".join((a.text_content() or "").split())
            if re.search(r"\b0\s+flyers\b", card_text, re.IGNORECASE):
                continue

            # Deduplicate retailer links by trailing numeric ID (e.g., -1049)
            id_match = re.search(r"-(\d+)(?:$|[/?#])", href)
            dedup_key = id_match.group(1) if id_match else href
            if dedup_key in seen_ids:
                continue
            seen_ids.add(dedup_key)

            slug_name = urlparse(href).path.rstrip("/").split("/")[-1]
            retailer_name = re.sub(r"-\d+$", "", slug_name).replace("-", " ").title()
            retailer_entries.append((retailer_name, href))

        filters = [f.lower() for f in site_config.get("retailer_filter", []) if f]
        if filters:
            retailer_entries = [
                (name, href)
                for name, href in retailer_entries
                if any(f in name.lower() or f in href.lower() for f in filters)
            ]

        max_retailers = site_config.get("max_retailers")
        if max_retailers is not None:
            retailer_entries = retailer_entries[:max_retailers]

        print(f"[*] Found {len(retailer_entries)} ClicFlyer retailer(s) to check.")
        downloaded: List[Path] = []
        max_flyers = site_config.get("max_flyers")

        for r_name, r_url in retailer_entries:
            sub_cfg = dict(site_config)
            sub_cfg["name"] = r_name
            downloaded.extend(
                self._download_clicflyer_retailer(r_url, sub_cfg, processed_keys, max_flyers=max_flyers)
            )
        return downloaded

    def _download_clicflyer_retailer(
        self,
        retailer_url: str,
        site_config: Dict[str, Any],
        processed_keys: Set[str],
        max_flyers: Optional[int] = None,
    ) -> List[Path]:
        doc = self._fetch_html(retailer_url)
        if doc is None:
            return []

        # Infer clean retailer name from page H1 if available
        h1_texts = [t.strip() for t in doc.xpath("//h1//text()") if t.strip()]
        inferred_store = site_config.get("name", "Unknown Store")
        if h1_texts:
            cleaned_h1 = re.sub(r"\s+Offers.*$", "", h1_texts[0], flags=re.IGNORECASE).strip()
            if cleaned_h1:
                inferred_store = cleaned_h1

        flyer_urls: List[str] = []
        seen: Set[str] = set()

        def _collect_flyers(fragment: lh.HtmlElement) -> None:
            for a in fragment.xpath('//a[contains(@href, "/flyers/")]'):
                href = urljoin(retailer_url, (a.get("href") or "").strip())
                if "/flyers/" in href and href not in seen:
                    seen.add(href)
                    flyer_urls.append(href)

        _collect_flyers(doc)

        # ClicFlyer retailer pages load active flyers asynchronously via POST .../Retailers/GetFlyers
        if not flyer_urls:
            rid_vals = doc.xpath('//input[@id="hdnRetailerId"]/@value')
            tok_vals = doc.xpath('//input[@name="__RequestVerificationToken"]/@value')
            if not rid_vals:
                id_match = re.search(r"-(\d+)(?:$|[/?#])", retailer_url)
                if id_match:
                    rid_vals = [id_match.group(1)]

            if rid_vals:
                rid = rid_vals[0]
                parsed = urlparse(retailer_url)
                ccl_prefix = parsed.path.split("/retailers")[0].rstrip("/")
                endpoint = f"{parsed.scheme}://{parsed.netloc}{ccl_prefix}/Retailers/GetFlyers?retailerid={rid}&pageno=1"
                headers = {"RequestVerificationToken": tok_vals[0]} if tok_vals else {}
                try:
                    resp = self.session.post(
                        endpoint,
                        json={"pageno": 1, "retailerid": rid},
                        headers=headers,
                        timeout=self.timeout,
                    )
                    if resp.ok and resp.text.strip():
                        _collect_flyers(lh.fromstring(resp.text))
                except Exception as exc:
                    print(f"    [!] Failed GetFlyers AJAX call for {retailer_url}: {exc}")

        if max_flyers is not None:
            flyer_urls = flyer_urls[:max_flyers]

        print(f"    - {inferred_store}: {len(flyer_urls)} flyer(s) queued.")
        downloaded: List[Path] = []
        for f_url in flyer_urls:
            sub_cfg = dict(site_config)
            sub_cfg["name"] = inferred_store
            pdf_path = self._download_clicflyer_flyer(f_url, sub_cfg, processed_keys)
            if pdf_path:
                downloaded.append(pdf_path)
        return downloaded

    def _download_clicflyer_flyer(
        self,
        flyer_url: str,
        site_config: Dict[str, Any],
        processed_keys: Set[str],
    ) -> Optional[Path]:
        id_match = re.search(r"-(\d+)(?:$|[/?#])", flyer_url)
        flyer_id = id_match.group(1) if id_match else slugify(flyer_url)
        flyer_key = f"clicflyer:{flyer_id}"

        if flyer_key in processed_keys:
            print(f"    [skip] Already processed {flyer_key} ({flyer_url})")
            return None

        doc = self._fetch_html(flyer_url)
        if doc is None:
            return None

        # Extract store name, validity, and flyer page image URLs
        h1_texts = [t.strip() for t in doc.xpath("//h1//text()") if t.strip()]
        store_name = site_config.get("name", "Unknown Store")
        if h1_texts:
            cleaned = re.sub(r"\s+Flyers.*$", "", h1_texts[0], flags=re.IGNORECASE).strip()
            if cleaned:
                store_name = cleaned

        page_text = " ".join(doc.xpath("//body//text()"))
        validity_match = re.search(r"Valid\s+Till\s+[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}", page_text, re.IGNORECASE)
        promo_validity = validity_match.group(0).strip() if validity_match else ""

        img_urls: List[str] = []
        seen_imgs: Set[str] = set()
        for img in doc.xpath("//img"):
            cls = img.get("class") or ""
            src = (img.get("src") or img.get("data-src") or "").strip()
            if "zoom" in cls and src and src not in seen_imgs:
                seen_imgs.add(src)
                img_urls.append(urljoin(flyer_url, src))

        if not img_urls:
            print(f"    [!] No flyer page images found on {flyer_url}")
            return None

        slug_part = urlparse(flyer_url).path.rstrip("/").split("/")[-1]
        out_stem = f"{slugify(store_name, 25)}__{slugify(slug_part, 50)}"
        out_pdf = self.raw_dir / f"{out_stem}.pdf"
        if out_pdf.exists() and out_pdf.with_suffix(".meta.json").exists():
            print(f"    [skip] Already downloaded locally: {out_pdf.name}")
            return out_pdf

        print(f"    [*] Downloading {len(img_urls)} page(s) for '{store_name}' ({promo_validity or 'no date'})...")

        def _fetch_page_image(args: Tuple[int, str]) -> Optional[Tuple[int, int, int, bytes]]:
            idx, img_url = args
            candidates = [img_url]
            if "cdn.clicflyer.net" in img_url:
                candidates.append(img_url.replace("cdn.clicflyer.net", "cdn.clicflyer.com"))

            last_exc: Optional[Exception] = None
            for cand_url in candidates:
                try:
                    resp = self.session.get(cand_url, timeout=self.timeout)
                    resp.raise_for_status()
                    with Image.open(io.BytesIO(resp.content)) as im:
                        rgb = im.convert("RGB")
                        w, h = rgb.size
                        png_buf = io.BytesIO()
                        rgb.save(png_buf, format="PNG")
                        return (idx, w, h, png_buf.getvalue())
                except Exception as exc:
                    last_exc = exc
            print(f"      [!] Failed page {idx} ({img_url}): {last_exc}")
            return None

        with ThreadPoolExecutor(max_workers=min(4, len(img_urls))) as pool:
            fetched_pages = list(pool.map(_fetch_page_image, enumerate(img_urls, start=1)))

        pdf_doc = fitz.open()
        pages_added = 0
        for item in fetched_pages:
            if item is None:
                continue
            _idx, w, h, png_bytes = item
            page = pdf_doc.new_page(width=w, height=h)
            page.insert_image(fitz.Rect(0, 0, w, h), stream=png_bytes)
            pages_added += 1

        if pages_added == 0:
            pdf_doc.close()
            return None

        pdf_doc.save(str(out_pdf), deflate=True)
        pdf_doc.close()

        meta = {
            "flyer_key": flyer_key,
            "source_url": flyer_url,
            "store_name": store_name,
            "promo_validity": promo_validity,
            "currency": site_config.get("currency", "AED"),
            "pages": pages_added,
        }
        out_pdf.with_suffix(".meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        print(f"    [OK] Saved flyer PDF ({pages_added} pages): {out_pdf.name}")
        return out_pdf

    # ------------------------------------------------------------------
    # Direct PDF & Generic Website Adapters
    # ------------------------------------------------------------------
    def _download_direct_pdf(
        self,
        pdf_url: str,
        site_config: Dict[str, Any],
        processed_keys: Set[str],
    ) -> List[Path]:
        flyer_key = f"url:{pdf_url}"
        if flyer_key in processed_keys:
            print(f"    [skip] Already processed {pdf_url}")
            return []

        try:
            resp = self.session.get(pdf_url, timeout=self.timeout)
            resp.raise_for_status()
            if b"%PDF" not in resp.content[:1024]:
                print(f"    [!] URL did not return valid PDF bytes: {pdf_url}")
                return []

            store_name = site_config.get("name", "Direct PDF")
            url_name = Path(urlparse(pdf_url).path).stem or "document"
            out_pdf = self.raw_dir / f"{slugify(store_name, 25)}__{slugify(url_name, 45)}.pdf"
            out_pdf.write_bytes(resp.content)

            meta = {
                "flyer_key": flyer_key,
                "source_url": pdf_url,
                "store_name": store_name,
                "promo_validity": "",
                "currency": site_config.get("currency", "AED"),
            }
            out_pdf.with_suffix(".meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
            print(f"    [OK] Downloaded direct PDF: {out_pdf.name}")
            return [out_pdf]
        except Exception as exc:
            print(f"    [!] Error downloading PDF {pdf_url}: {exc}")
            return []

    def _handle_generic_pdf_page(
        self,
        site_config: Dict[str, Any],
        processed_keys: Set[str],
    ) -> List[Path]:
        page_url = site_config["url"]
        doc = self._fetch_html(page_url)
        if doc is None:
            return []

        pdf_links: List[str] = []
        seen: Set[str] = set()
        for a in doc.xpath("//a[@href]"):
            href = (a.get("href") or "").strip()
            if ".pdf" in href.lower():
                abs_url = urljoin(page_url, href)
                if abs_url not in seen:
                    seen.add(abs_url)
                    pdf_links.append(abs_url)

        max_flyers = site_config.get("max_flyers")
        if max_flyers is not None:
            pdf_links = pdf_links[:max_flyers]

        if not pdf_links:
            print(f"    [!] No direct .pdf links found on {page_url}.")
            return []

        downloaded: List[Path] = []
        for pdf_link in pdf_links:
            downloaded.extend(self._download_direct_pdf(pdf_link, site_config, processed_keys))
        return downloaded

    def _fetch_html(self, url: str) -> Optional[lh.HtmlElement]:
        try:
            resp = self.session.get(url, timeout=self.timeout)
            resp.raise_for_status()
            return lh.fromstring(resp.text)
        except Exception as exc:
            print(f"    [!] Failed to fetch {url}: {exc}")
            return None
