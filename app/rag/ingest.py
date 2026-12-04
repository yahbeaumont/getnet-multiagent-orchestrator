"""Ingestion CLI.

    python -m app.rag.ingest fetch     # download the sources listed in data/sources/urls.txt
    python -m app.rag.ingest build     # clean, chunk and index the cached pages
    python -m app.rag.ingest stats     # show index statistics

Fetching tries a direct request first and falls back to a text reader when the site
blocks datacenter IPs (the Brazilian Getnet site answers 403 to cloud egress).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.core.config import ROOT_DIR, Settings
from app.rag.corpus import build_chunks, parse_reader_file
from app.rag.store import KnowledgeIndex

SOURCES = ROOT_DIR / "data" / "sources" / "urls.txt"
READER = "https://r.jina.ai/"
BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


def slug_for(url: str) -> str:
    parsed = urlparse(url)
    host = parsed.netloc.replace(".", "_")
    path = parsed.path.strip("/").replace("/", "__") or "root"
    digest = hashlib.sha1(url.encode()).hexdigest()[:8]
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", f"{host}__{path}")[:120]
    return f"{slug}__{digest}.md"


def _direct(url: str) -> str | None:
    try:
        response = httpx.get(url, headers={"User-Agent": BROWSER_UA}, timeout=25, follow_redirects=True)
    except httpx.HTTPError:
        return None
    if response.status_code != 200 or "Access Denied" in response.text[:500]:
        return None
    return response.text


def _reader(url: str) -> str | None:
    try:
        response = httpx.get(
            READER + url,
            headers={"User-Agent": BROWSER_UA, "Accept": "text/plain", "X-Return-Format": "markdown"},
            timeout=60,
            follow_redirects=True,
        )
    except httpx.HTTPError:
        return None
    return response.text if response.status_code == 200 else None


def fetch(urls: list[str], raw_dir: Path) -> int:
    raw_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = raw_dir / "manifest.jsonl"
    failures = 0
    with manifest_path.open("a", encoding="utf-8") as manifest:
        for url in urls:
            target = raw_dir / slug_for(url)
            if target.exists() and target.stat().st_size > 500:
                print(f"cached  {url}")
                continue
            html = _direct(url)
            source = "direct"
            if html is None:
                html = _reader(url)
                source = "reader"
            if html is None:
                failures += 1
                print(f"failed  {url}")
                continue
            if source == "direct":
                try:
                    import trafilatura  # optional extra; absent in the minimal image
                except ImportError:
                    trafilatura = None
                extracted = trafilatura.extract(html, include_links=False) if trafilatura else None
                if not extracted:
                    failures += 1
                    print(f"failed  {url} (no extractor)")
                    continue
                body = extracted
            else:
                body = html
            title = ""
            for line in body.splitlines()[:12]:
                if line.startswith("Title:"):
                    title = line.removeprefix("Title:").strip()
                    break
            if source == "direct":
                title = title or url
                body = f"Title: {title}\nURL Source: {url}\n\nMarkdown Content:\n{body}"
            target.write_text(body, encoding="utf-8")
            manifest.write(
                json.dumps(
                    {
                        "url": url,
                        "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
                        "source": source,
                        "bytes": len(body),
                    }
                )
                + "\n"
            )
            print(f"ok      {url} ({source})")
            time.sleep(0.3)
    return failures


def build(raw_dir: Path, index_dir: Path, dense: bool, dim: int) -> KnowledgeIndex:
    documents = [doc for path in sorted(raw_dir.glob("*.md")) if (doc := parse_reader_file(path))]
    if not documents:
        raise SystemExit(f"no documents found in {raw_dir}; run `fetch` first")
    chunks = build_chunks(documents)
    index = KnowledgeIndex.build(chunks, dense=dense, dim=dim)
    index.save(index_dir)
    print(
        f"built index: {len(chunks)} chunks from {len(documents)} documents "
        f"({len({c.lang for c in chunks})} languages, dense={dense}) -> {index_dir}"
    )
    return index


def main(argv: list[str] | None = None) -> int:
    settings = Settings()
    parser = argparse.ArgumentParser(description="Getnet knowledge ingestion")
    parser.add_argument("command", choices=["fetch", "build", "stats"])
    parser.add_argument("--raw-dir", type=Path, default=settings.raw_dir)
    parser.add_argument("--index-dir", type=Path, default=settings.index_dir)
    parser.add_argument("--no-dense", action="store_true", help="skip dense vectors (BM25 only)")
    args = parser.parse_args(argv)

    if args.command == "fetch":
        urls = [
            line.strip()
            for line in SOURCES.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")
        ]
        failures = fetch(urls, args.raw_dir)
        print(f"{len(urls) - failures}/{len(urls)} pages cached")
        return 1 if failures else 0

    if args.command == "build":
        build(args.raw_dir, args.index_dir, not args.no_dense, settings.embeddings_dim)
        return 0

    index = KnowledgeIndex.load(args.index_dir)
    stats = index.stats()
    print(json.dumps(stats.__dict__, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
