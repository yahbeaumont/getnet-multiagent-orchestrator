"""Corpus building: parse reader output, suppress boilerplate, chunk by headings.

The cleaning step is intentionally corpus-aware. Navigation and footer blocks repeat
across pages, so any short line that appears in more than 30 % of the documents is
treated as boilerplate and removed everywhere. That is simpler and more robust than
maintaining a hand-written selector list for each site template.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

from app.core.text import collapse_whitespace, detect_language, normalize

HEADER_KEYS = ("Title:", "URL Source:", "Final URL:", "Published Time:", "Markdown Content:")
LINK_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")  # images
ANCHOR_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
EMPTY_ANCHOR_RE = re.compile(r"\[\]\([^)]*\)")
IMAGE_ALT_RE = re.compile(r"!\[[^\]]*\]")
URL_RE = re.compile(r"https?://\S+")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
NOISE_LINE_RE = re.compile(
    r"(cookie|privacidade|whatsapp|4002-?4000|4003-?4000|0800|fale conosco|minha conta|"
    r"central de ajuda|baixar app|qr code|siga-nos|ouvidoria|canal aberto|política de|"
    r"mapa do site|todos os direitos|cnpj:|baixe o app|aponte a câmera|google play|"
    r"app store|acesse pelas lojas|já é cliente|quero ser cliente|como podemos te ajudar|"
    r"cadastro sem produto|pelo whatsapp|pelo telefone|atendimento - 0)"
)


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    url: str
    title: str
    lang: str
    section: str
    text: str
    fetched_at: str
    content_hash: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass
class Document:
    doc_id: str
    url: str
    title: str
    lang: str
    fetched_at: str
    markdown: str


def parse_reader_file(path: Path) -> Document | None:
    raw = path.read_text(encoding="utf-8", errors="ignore")
    title = ""
    url = ""
    fetched_at = ""
    body = raw
    for index, line in enumerate(raw.splitlines()):
        if line.startswith("Title:"):
            title = line.removeprefix("Title:").strip()
        elif line.startswith("URL Source:"):
            url = line.removeprefix("URL Source:").strip()
        elif line.startswith("Published Time:"):
            fetched_at = line.removeprefix("Published Time:").strip()
        elif line.strip() == "Markdown Content:":
            body = "\n".join(raw.splitlines()[index + 1 :])
            break
    if not url or not title:
        return None
    if "página não encontrada" in title.lower() or "page not found" in title.lower():
        return None
    doc_id = hashlib.sha1(url.encode()).hexdigest()[:10]
    lang = detect_language(f"{title} {body[:600]}", fallback="pt" if "getnet.com.br" in url else "en")
    return Document(doc_id=doc_id, url=url, title=title, lang=lang, fetched_at=fetched_at, markdown=body)


def _normalize_line(line: str) -> str:
    text = ANCHOR_RE.sub(r"\1", line)
    text = re.sub(r"[*_`>|#\-]+", " ", text)
    text = collapse_whitespace(text).lower()
    return text.strip(" .:;,")


def trim_site_chrome(markdown: str) -> str:
    """Drop the global header/footer of the Brazilian site template.

    The reader output starts with a mega-menu that ends at the "AVANÇAR" button and ends
    with the sitemap footer. Cutting those anchors is more reliable than trying to list
    every menu label, and it is a no-op for pages without those markers.
    """
    lines = markdown.splitlines()
    nav_end = -1
    for index, line in enumerate(lines):
        # First "AVANÇAR" closes the mega-menu; later "Open" labels belong to footer
        # accordions, so they must not be used as the cut point.
        if "AVANÇAR" in line:
            nav_end = index
            break
    if nav_end > 0:
        lines = lines[nav_end + 1 :]
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped in {"Mapa do site", "Siga-nos"} or "Central de Relacionamento" in stripped:
            lines = lines[:index]
            break
    return "\n".join(lines)


def clean_markdown(markdown: str, boilerplate: set[str] | None = None) -> str:
    """Remove images, links markup, menus and duplicated navigation lines."""
    boilerplate = boilerplate or set()
    markdown = trim_site_chrome(markdown)
    lines = markdown.splitlines()
    cleaned: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            cleaned.append("")
            continue
        stripped = LINK_RE.sub("", stripped)
        stripped = EMPTY_ANCHOR_RE.sub("", stripped)
        stripped = IMAGE_ALT_RE.sub("", stripped)
        stripped = URL_RE.sub("", stripped)
        if not stripped.strip():
            continue
        if not re.search(r"[A-Za-zÀ-ÿ]", stripped):
            continue
        # The reader truncates some menu links as "*   #### [Label](" — navigation only.
        if stripped.rstrip().endswith(("](", "#", "](#")) or "](#" in stripped:
            continue
        # Menu entries carry a 5-hash description: "#### [Pix ##### Receba em segundos]".
        if "##### " in stripped or stripped.lower() == "hidden title":
            continue
        if NOISE_LINE_RE.search(stripped.lower()) and len(stripped) < 200:
            continue
        normalized = _normalize_line(stripped)
        if normalized in boilerplate:
            continue
        if len(normalized) < 3:
            continue
        if stripped.startswith(("*   ", "-   ", "    *")) and normalized.count(" ") < 3:
            # Short navigation bullets such as "Sou cliente" carry no knowledge.
            continue
        cleaned.append(ANCHOR_RE.sub(r"\1", stripped))
    text = "\n".join(cleaned)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return _drop_consent_blocks(text).strip()


CONSENT_TERMS = ("cookie", "consent", "privacy preference", "vendor", "behavioural advertising")


def _drop_consent_blocks(text: str) -> str:
    """Remove paragraphs from cookie/consent banners that survive line-level filters."""
    blocks = re.split(r"\n\s*\n", text)
    kept = [block for block in blocks if sum(1 for term in CONSENT_TERMS if term in block.lower()) < 2]
    return "\n\n".join(kept)


def find_boilerplate(documents: list[Document], threshold: float = 0.3) -> set[str]:
    counts: Counter[str] = Counter()
    for doc in documents:
        seen = set()
        for line in doc.markdown.splitlines():
            normalized = _normalize_line(LINK_RE.sub("", line))
            if 8 <= len(normalized) <= 160 and normalized not in seen:
                seen.add(normalized)
                counts[normalized] += 1
    cutoff = max(3, int(len(documents) * threshold))
    return {line for line, count in counts.items() if count >= cutoff}


def chunk_markdown(text: str, *, target_chars: int = 900, overlap_chars: int = 150) -> list[tuple[str, str]]:
    """Return (section, chunk_text) pairs, respecting heading boundaries."""
    chunks: list[tuple[str, str]] = []
    section_stack: list[tuple[int, str]] = []
    buffer: list[str] = []
    buffer_len = 0
    current_section = "Overview"

    def flush() -> None:
        nonlocal buffer, buffer_len
        body = "\n".join(buffer).strip()
        if len(body) >= 120:
            chunks.append((current_section, body))
        buffer, buffer_len = [], 0

    def section_title() -> str:
        return " > ".join(title for _, title in section_stack) or "Overview"

    for line in text.splitlines():
        heading = HEADING_RE.match(line.strip())
        if heading:
            flush()
            level = len(heading.group(1))
            title = collapse_whitespace(heading.group(2))
            section_stack = [(lvl, name) for lvl, name in section_stack if lvl < level]
            section_stack.append((level, title))
            current_section = section_title()
            continue
        if not line.strip():
            buffer.append("")
            continue
        buffer.append(line.strip())
        buffer_len += len(line)
        if buffer_len >= target_chars:
            flush()

    flush()

    # Add overlap between consecutive chunks so sentences cut at a boundary remain findable.
    if overlap_chars > 0 and len(chunks) > 1:
        overlapped: list[tuple[str, str]] = []
        for index, (section, body) in enumerate(chunks):
            if index == 0:
                overlapped.append((section, body))
                continue
            previous_tail = chunks[index - 1][1][-overlap_chars:]
            overlapped.append((section, f"{previous_tail}\n{body}"))
        chunks = overlapped
    return chunks


def build_chunks(documents: list[Document]) -> list[Chunk]:
    boilerplate = find_boilerplate(documents)
    chunks: list[Chunk] = []
    for doc in sorted(documents, key=lambda item: item.url):
        cleaned = clean_markdown(doc.markdown, boilerplate)
        slug = re.sub(r"[^a-z0-9]+", "-", normalize(doc.title))[:40].strip("-") or doc.doc_id
        for index, (section, body) in enumerate(chunk_markdown(cleaned)):
            digest = hashlib.sha1(f"{doc.doc_id}:{index}:{body}".encode()).hexdigest()[:10]
            chunks.append(
                Chunk(
                    chunk_id=f"{slug}-{index:04d}",
                    doc_id=doc.doc_id,
                    url=doc.url,
                    title=doc.title,
                    lang=doc.lang,
                    section=section,
                    text=body,
                    fetched_at=doc.fetched_at,
                    content_hash=digest,
                )
            )
    return chunks
