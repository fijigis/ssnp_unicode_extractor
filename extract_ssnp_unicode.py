#!/usr/bin/env python3
"""Extract Unicode text from SSNP Volume 1 PDF using a legacy SILDoulosNP map.

This is a span-aware extractor. It only rewrites text spans whose PDF font name
contains "SILDoulosNP". Other spans are left as extracted by PyMuPDF.

Usage:
  python extract_ssnp_unicode.py 32836_SSNP01.pdf -o ssnp_unicode.txt
  python extract_ssnp_unicode.py 32836_SSNP01.pdf --pages 169-171,234,238 -o sample.txt
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
import unicodedata
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import fitz  # PyMuPDF

# Fallback built-in map. A CSV next to this script can override/extend it.
BUILTIN_SEQUENCE_MAP: Dict[str, str] = {
    "2#": "\u0303",
}

BUILTIN_CHAR_MAP: Dict[str, str] = {
    "_": "\u0361",  # tie bar
    "$": "\u0323",  # dot below
    "0": "\u0304",  # macron / level mark (low-frequency, tentative)
    "5": "\u0301",  # acute (low-frequency, tentative)
    "3": "\u0303",  # tilde
    "#": "\u0303",  # tilde variant
    "†": "\u0303",  # tilde variant
    "7": "\u030c",  # caron
    "‡": "\u0301",  # acute
    "Š": "\u0300",  # grave
    "¼": "\u0308",  # diaeresis
    "ú": "\u0308",  # diaeresis
    "ƒ": "\u0325",  # voicelessness
    "½": "\u031f",  # fronting/advanced
    "‚": "\u0322",  # retroflex hook below
    ":": "\u02d0",
    "ë": "\u02d1",
    "'": "ˈ",
    "`": "ʔ",
    "à": "ɑ",
    "V": "ʌ",
    "F": "ə",
    "Q": "æ",
    "O": "ɔ",
    "E": "ɛ",
    "I": "ɪ",
    "U": "ʊ",
    "é": "ɨ",
    "ä": "ʉ",
    "Œ": "i",
    "P": "ɸ",
    "B": "β",
    "è": "θ",
    "å": "ð",
    "G": "ɣ",
    "K": "ŋ",
    "T": "ṭ",
    "D": "ḍ",
    "N": "ṇ",
    "M": "ł",
    "L": "ḷ",
    "R": "ṛ",
    "S": "ṣ",
    "Z": "ẓ",
    "C": "c\u0323",
    "J": "j\u0323",
    "X": "ỵ",
    "c": "č",
    "j": "ǰ",
    "}": "š",
    "{": "ž",
}

SUPERSCRIPT_MAP: Dict[str, str] = {
    "h": "ʰ",
    "w": "ʷ",
    "y": "ʸ",
    "j": "ʲ",
    "?": "?",
}


def _decode_escapes(s: str) -> str:
    # CSV uses \uXXXX so the file stays ASCII-safe.
    return bytes(s, "utf-8").decode("unicode_escape") if "\\" in s else s


def load_map(path: Optional[Path]) -> Tuple[Dict[str, str], Dict[str, str]]:
    seq = dict(BUILTIN_SEQUENCE_MAP)
    chmap = dict(BUILTIN_CHAR_MAP)
    if path is None or not path.exists():
        return seq, chmap
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            source = row["source"]
            target = _decode_escapes(row["target"])
            if len(source) > 1:
                seq[source] = target
            else:
                chmap[source] = target
    return seq, chmap


def convert_sildoulos(text: str, seq_map: Dict[str, str], char_map: Dict[str, str]) -> str:
    # First collapse multi-character legacy sequences such as 2#.
    for src in sorted(seq_map, key=len, reverse=True):
        text = text.replace(src, seq_map[src])
    out = "".join(char_map.get(c, c) for c in text)
    return unicodedata.normalize("NFC", out)


def is_superscript_span(span: dict, line: dict) -> bool:
    """Heuristic for small raised spans used as h/w/y modifiers.

    PyMuPDF reports these as separate spans, typically size 6 vs size 9.
    We only treat SILDoulosNP spans as superscript if they are clearly smaller
    than the largest span in the same line and consist of known modifier chars.
    """
    text = span.get("text", "")
    if not text or any(c not in SUPERSCRIPT_MAP for c in text):
        return False
    sizes = [s.get("size", 0) for s in line.get("spans", [])]
    max_size = max(sizes) if sizes else span.get("size", 0)
    return span.get("size", max_size) <= max_size * 0.75


def convert_span(span: dict, line: dict, seq_map: Dict[str, str], char_map: Dict[str, str]) -> str:
    text = span.get("text", "")
    font = span.get("font", "")
    if "SILDoulosNP" not in font:
        return text
    if is_superscript_span(span, line):
        return "".join(SUPERSCRIPT_MAP.get(c, c) for c in text)
    return convert_sildoulos(text, seq_map, char_map)


def normalize_spaces(line: str) -> str:
    # Keep internal multiple spaces in tables? We only trim trailing whitespace.
    return re.sub(r"[ \t]+$", "", line)


def extract_page(page: fitz.Page, seq_map: Dict[str, str], char_map: Dict[str, str]) -> str:
    data = page.get_text("dict")
    lines: List[str] = []
    for block in data.get("blocks", []):
        if "lines" not in block:
            continue
        for line in block.get("lines", []):
            spans = sorted(line.get("spans", []), key=lambda s: s["bbox"][0])
            parts = [convert_span(span, line, seq_map, char_map) for span in spans]
            lines.append(normalize_spaces("".join(parts)))
        # Blank line between blocks improves readability.
        if lines and lines[-1] != "":
            lines.append("")
    # Avoid excess blanks at page end.
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)


def parse_pages(spec: Optional[str], n_pages: int) -> Iterable[int]:
    """Return zero-based page indices from a 1-based page spec."""
    if not spec:
        return range(n_pages)
    pages = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            start, end = int(a), int(b)
            pages.update(range(start - 1, end))
        else:
            pages.add(int(part) - 1)
    return [p for p in sorted(pages) if 0 <= p < n_pages]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", type=Path)
    ap.add_argument("-o", "--output", type=Path, default=Path("ssnp_unicode.txt"))
    ap.add_argument("--map", type=Path, default=Path(__file__).with_name("sildoulosnp_map.csv"))
    ap.add_argument("--pages", help="1-based pages, e.g. 169-171,234,238")
    ap.add_argument("--no-page-markers", action="store_true")
    args = ap.parse_args(argv)

    seq_map, char_map = load_map(args.map)
    pdf = fitz.open(args.pdf)
    selected_pages = list(parse_pages(args.pages, len(pdf)))

    with args.output.open("w", encoding="utf-8", newline="\n") as out:
        for i, pno in enumerate(selected_pages):
            if i:
                out.write("\n\n")
            if not args.no_page_markers:
                out.write(f"\n=== PDF page {pno + 1} ===\n\n")
            out.write(extract_page(pdf[pno], seq_map, char_map))
            out.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
