#!/usr/bin/env python3
"""Build a character inventory and optional glyph atlas for SILDoulosNP spans."""
from __future__ import annotations

import argparse
import csv
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import fitz
from PIL import Image, ImageDraw, ImageFont

from extract_ssnp_unicode import load_map


def collect(pdf_path: Path):
    pdf = fitz.open(pdf_path)
    counts = Counter()
    examples = defaultdict(list)
    fonts = {}
    for pno, page in enumerate(pdf, start=1):
        for font in page.get_fonts(full=True):
            xref, name = font[0], font[3]
            if "SILDoulosNP" in name and xref not in fonts:
                fonts[xref] = name
        for block in page.get_text("dict").get("blocks", []):
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    if "SILDoulosNP" not in span.get("font", ""):
                        continue
                    for ch in span.get("text", ""):
                        counts[ch] += 1
                        if ch != " " and len(examples[ch]) < 5:
                            examples[ch].append((pno, span["font"], span["text"]))
    return pdf, counts, examples, fonts


def write_csv(path: Path, counts, examples, seq_map, char_map):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["char", "codepoint", "count", "unicode_name", "mapped_target", "target_names", "examples"])
        for ch, n in sorted(counts.items(), key=lambda x: ord(x[0])):
            target = char_map.get(ch, ch)
            names = " + ".join(unicodedata.name(c, "?") for c in target)
            ex = " || ".join(f"p{p}:{text}" for p, font, text in examples.get(ch, []))
            w.writerow([ch, f"U+{ord(ch):04X}", n, unicodedata.name(ch, "?"), target, names, ex])


def extract_font(pdf: fitz.Document, fonts, outdir: Path) -> Path | None:
    outdir.mkdir(parents=True, exist_ok=True)
    for xref, name in fonts.items():
        if name.endswith("SILDoulosNP") or name == "SILDoulosNP":
            fname, ext, typ, data = pdf.extract_font(xref)
            path = outdir / f"{xref}_{fname}.{ext}"
            path.write_bytes(data)
            return path
    return None


def make_atlas(path: Path, chars, font_path: Path):
    font = ImageFont.truetype(str(font_path), 80)
    chars = [c for c in chars if c != " "]
    cell_w, cell_h = 155, 130
    cols = 6
    rows = (len(chars) + cols - 1) // cols
    img = Image.new("RGB", (cols * cell_w, rows * cell_h), "white")
    draw = ImageDraw.Draw(img)
    for i, ch in enumerate(chars):
        x = (i % cols) * cell_w + 10
        y = (i // cols) * cell_h + 5
        draw.text((x, y), ch, font=font, fill="black")
        label = f"{repr(ch)[1:-1]} U+{ord(ch):04X}"
        draw.text((x, y + 85), label, fill="black")
    img.save(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--map", type=Path, default=Path(__file__).with_name("sildoulosnp_map.csv"))
    ap.add_argument("--outdir", type=Path, default=Path("inventory"))
    args = ap.parse_args()

    args.outdir.mkdir(parents=True, exist_ok=True)
    seq_map, char_map = load_map(args.map)
    pdf, counts, examples, fonts = collect(args.pdf)
    write_csv(args.outdir / "sildoulosnp_inventory.csv", counts, examples, seq_map, char_map)
    font_path = extract_font(pdf, fonts, args.outdir / "fonts")
    if font_path:
        make_atlas(args.outdir / "sildoulosnp_glyph_atlas.png", sorted(counts), font_path)
        print(f"Wrote atlas from {font_path}")
    print(f"Wrote {args.outdir / 'sildoulosnp_inventory.csv'}")

if __name__ == "__main__":
    main()
