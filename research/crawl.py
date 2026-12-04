"""Research crawler for the Getnet knowledge base.

Fetches official Getnet pages through a text-extraction reader (Jina Reader) because
the Brazilian site blocks datacenter IPs with Akamai. Results are cached on disk so the
corpus build is reproducible and network failures do not require a full re-run.

Usage: python3 research/crawl.py [urls.txt]
"""

from __future__ import annotations

import hashlib
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import httpx

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "raw"
READER = "https://r.jina.ai/"
HEADERS = {
    "User-Agent": "getnet-multiagent-research/1.0 (+https://github.com/)",
    "Accept": "text/plain",
    "X-Return-Format": "markdown",
    "X-Timeout": "40",
}


def slug_for(url: str) -> str:
    parsed = urlparse(url)
    host = parsed.netloc.replace(".", "_")
    path = parsed.path.strip("/").replace("/", "__") or "root"
    digest = hashlib.sha1(url.encode()).hexdigest()[:8]
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", f"{host}__{path}")[:120]
    return f"{slug}__{digest}.md"


def fetch(url: str) -> tuple[str, str, int]:
    out = RAW / slug_for(url)
    if out.exists() and out.stat().st_size > 500:
        return url, "cached", out.stat().st_size
    try:
        resp = httpx.get(READER + url, headers=HEADERS, timeout=90, follow_redirects=True)
        if resp.status_code == 200 and len(resp.text) > 300:
            out.write_text(resp.text, encoding="utf-8")
            return url, f"ok({resp.status_code})", len(resp.text)
        return url, f"http {resp.status_code}", 0
    except Exception as exc:  # noqa: BLE001 - research script reports per-URL failures
        return url, f"error {type(exc).__name__}", 0


def main() -> int:
    RAW.mkdir(parents=True, exist_ok=True)
    urls_file = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "urls.txt"
    urls = [line.strip() for line in urls_file.read_text().splitlines() if line.strip()]
    failures = 0
    with ThreadPoolExecutor(max_workers=3) as pool:
        for url, status, size in pool.map(fetch, urls):
            print(f"{status:14} {size:>7} {url}", flush=True)
            failures += not status.startswith(("ok", "cached"))
            time.sleep(0.2)
    print(f"\n{len(urls) - failures}/{len(urls)} pages available")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
