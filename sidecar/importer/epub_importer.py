"""EPUB novel chapter parser and importer (Phase 6)."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from bs4 import BeautifulSoup
import ebooklib
from ebooklib import epub

from importer.txt_importer import ParsedChapter


@dataclass
class ParsedEpubNovel:
    title: str
    author: Optional[str]
    language: str
    cover_bytes: Optional[bytes]
    cover_filename: Optional[str]
    chapters: List[ParsedChapter]


def parse_epub_novel(epub_bytes: bytes, filename: str) -> ParsedEpubNovel:
    """Parse an EPUB file from bytes into structured novel and chapters."""
    # Write to a temporary in-memory buffer or temp file for ebooklib
    book = epub.read_epub(io.BytesIO(epub_bytes), options={"ignore_ncx": True})

    # 1. Metadata
    titles = book.get_metadata("DC", "title")
    title = titles[0][0] if titles and titles[0] else Path(filename).stem.replace("_", " ").title()

    creators = book.get_metadata("DC", "creator")
    author = creators[0][0] if creators and creators[0] else None

    langs = book.get_metadata("DC", "language")
    language = langs[0][0] if langs and langs[0] else "en"

    # 2. Extract cover image if present
    cover_bytes: Optional[bytes] = None
    cover_filename: Optional[str] = None

    # Check ITEM_COVER first
    for item in book.get_items_of_type(ebooklib.ITEM_COVER):
        cover_bytes = item.get_content()
        cover_filename = item.get_name()
        break

    if not cover_bytes:
        # Check images with 'cover' in name
        for item in book.get_items_of_type(ebooklib.ITEM_IMAGE):
            name = (item.get_name() or "").lower()
            if "cover" in name:
                cover_bytes = item.get_content()
                cover_filename = item.get_name()
                break

    # 3. Extract documents from spine
    parsed_chapters: List[ParsedChapter] = []
    chap_idx = 1

    # Documents to inspect
    spine_items = []
    if book.spine:
        for item_id, _ in book.spine:
            item = book.get_item_with_id(item_id)
            if item and item.get_type() == ebooklib.ITEM_DOCUMENT:
                spine_items.append(item)
    if not spine_items:
        spine_items = list(book.get_items_of_type(ebooklib.ITEM_DOCUMENT))

    for doc in spine_items:
        raw_html = doc.get_content().decode("utf-8", errors="replace")
        soup = BeautifulSoup(raw_html, "html.parser")

        # Remove scripts, styles
        for tag in soup(["script", "style", "nav"]):
            tag.decompose()

        # Find heading
        heading = None
        for h in soup.find_all(["h1", "h2", "h3"]):
            text = h.get_text().strip()
            if text and len(text) < 120:
                heading = text
                break

        if not heading:
            title_tag = soup.find("title")
            if title_tag:
                t_text = title_tag.get_text().strip()
                if t_text and len(t_text) < 120 and t_text.lower() != title.lower():
                    heading = t_text

        # Extract text paragraphs
        paragraphs = []
        p_tags = soup.find_all("p")
        if p_tags:
            for p in p_tags:
                pt = p.get_text().strip()
                if pt:
                    paragraphs.append(pt)
        else:
            # Fallback to body text splitlines
            body = soup.find("body") or soup
            for line in body.get_text().splitlines():
                lt = line.strip()
                if lt:
                    paragraphs.append(lt)

        cleaned_text = "\n\n".join(paragraphs).strip()
        words = len(cleaned_text.split())

        # Discard tiny non-content pages (e.g. copyright / cover placeholder < 20 words)
        # unless it has a clear heading
        if words < 20 and not heading:
            continue

        chapter_title = heading or f"Chapter {chap_idx}"
        parsed_chapters.append(
            ParsedChapter(
                index=chap_idx,
                title=chapter_title,
                text=cleaned_text,
                word_count=words,
            )
        )
        chap_idx += 1

    # If no chapters passed the filter, keep raw documents
    if not parsed_chapters and spine_items:
        for idx, doc in enumerate(spine_items, start=1):
            soup = BeautifulSoup(doc.get_content(), "html.parser")
            text = soup.get_text(separator="\n\n").strip()
            words = len(text.split())
            parsed_chapters.append(
                ParsedChapter(
                    index=idx,
                    title=f"Section {idx}",
                    text=text,
                    word_count=words,
                )
            )

    return ParsedEpubNovel(
        title=title,
        author=author,
        language=language,
        cover_bytes=cover_bytes,
        cover_filename=cover_filename,
        chapters=parsed_chapters,
    )
