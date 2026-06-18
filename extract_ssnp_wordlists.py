#!/usr/bin/env python3
"""Extract structured Unicode word-list tables from SSNP Volume 1 PDF.

This script builds on extract_ssnp_unicode.py. It uses the same legacy
SILDoulosNP mapping, but keeps layout coordinates so that the word-list tables
can be emitted as CSV/TSV/JSONL rather than plain text.

Outputs:
  - long table: one row per (wordlist section, language/location, concept item)
  - wide table: one row per (wordlist section, concept item), location codes as columns
  - locations table: metadata for location codes

Usage:
  python extract_ssnp_wordlists.py 32836_SSNP01.pdf --out-dir out_wordlists
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import fitz  # PyMuPDF

# Import the span/font conversion helpers from the neighboring extractor.
THIS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(THIS_DIR))
import extract_ssnp_unicode as text_extractor  # noqa: E402


@dataclass
class CharUnit:
    x0: float
    x1: float
    y0: float
    y1: float
    text: str
    order: int


@dataclass
class RowGroup:
    y: float
    chars: List[CharUnit]

    @property
    def text(self) -> str:
        return "".join(c.text for c in sorted(self.chars, key=lambda c: c.order))


@dataclass
class ItemHeader:
    number: int
    gloss: str
    x: float


B_LOCATIONS = {
    "TOR": ("Torwali Kohistani", "Bahrain (Swat)", "B"),
    "CHL": ("Chail Torwali Kohistani", "Chail Valley (Swat)", "C"),
    "DSH": ("Dashwa Kohistani", "Kukinel (near Kalam)", "C"),
    "KAL": ("Kalami Kohistani (Garwa)", "Kalam (Swat)", "B"),
    "USH": ("Ushu Kohistani", "Ushu (Swat)", "B"),
    "THL": ("Thal Kohistani", "Thal (Dir)", "C"),
    "LAM": ("Lamuti Kohistani", "Lamuti (Dir)", "C"),
    "RAJ": ("Rajkoti Kohistani", "Rajkot/Patrak (Dir)", "B"),
    "KLK": ("Kalkoti Kohistani", "Kalkot (Dir)", "B"),
}

D_LOCATIONS = {
    "KAN": ("Kandia Kohistani", "Kandia Valley", "A"),
    "DUB": ("Duber Kohistani", "Upper Duber Valley", "A"),
    "SEO": ("Seo Kohistani", "Seo Village", "A"),
    "PAT": ("Patan Kohistani", "Patan Village", "A"),
    "JIJ": ("Jijal Kohistani", "Jijal", "A"),
    "CHM": ("Chilisso (Mahrin)", "Mahrin Village", "B"),
    "CHJ": ("Chilisso (Jalkot)", "Jalkot", "B"),
    "GAB": ("Gowro", "Mahrin Village", "B"),
    "BAT": ("Bateri", "Batera Village", "B"),
}

C1_LOCATION = {
    "USJ": ("Ushojo", "Karial, Swat", "A"),
}

C2_LOCATION = {
    "USJ_SUPP": ("Ushojo supplementary", "Karial, Swat", "A"),
}

SECTION_SPECS = {
    "B.1": {
        "title": "Swat and Dir Kohistan Word Lists",
        "wordlist_id": "swat_dir_kohistan",
        "pdf_pages": range(181, 199),  # 1-based inclusive range via Python half-open
        "locations": B_LOCATIONS,
        "kind": "multi",
    },
    "C.1": {
        "title": "Ushojo Word List",
        "wordlist_id": "ushojo",
        "pdf_pages": range(215, 218),
        "locations": C1_LOCATION,
        "kind": "single_numbered",
    },
    "C.2": {
        "title": "Ushojo Supplementary Word List",
        "wordlist_id": "ushojo_supplementary",
        "pdf_pages": range(218, 221),
        "locations": C2_LOCATION,
        "kind": "single_pairs",
    },
    "D.1": {
        "title": "Indus Kohistan Word Lists",
        "wordlist_id": "indus_kohistan",
        "pdf_pages": range(229, 248),
        "locations": D_LOCATIONS,
        "kind": "multi",
    },
}

# Header/footer regions and text to skip. Coordinates are PDF points.
TOP_SKIP = 40.0
BOTTOM_SKIP = 575.0
HEADER_RE = re.compile(r"(?:Appendix|APPENDIX|B\.1|C\.1|C\.2|D\.1|SWAT|USHOJO|INDUS|Location Code|Missing numbers)")
ITEM_RE = re.compile(r"(\d{1,3})\.\s*")


def normalize_text(s: str) -> str:
    s = unicodedata.normalize("NFC", s)
    s = re.sub(r"[ \t]+", " ", s)
    return s.strip()


def char_units_from_page(page: fitz.Page, seq_map: Dict[str, str], char_map: Dict[str, str]) -> List[CharUnit]:
    """Return converted character units with coordinates.

    This uses rawdict chars rather than line text so that long cells spanning
    multiple printed columns can still be split at the column starts.
    """
    out: List[CharUnit] = []
    order = 0
    raw = page.get_text("rawdict")
    for block in raw.get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                font = span.get("font", "")
                is_legacy = "SILDoulosNP" in font
                span_text = "".join(ch.get("c", "") for ch in span.get("chars", []))
                span_for_super = dict(span)
                span_for_super["text"] = span_text
                is_super = is_legacy and text_extractor.is_superscript_span(span_for_super, line)
                for ch in span.get("chars", []):
                    c = ch.get("c", "")
                    if not c:
                        continue
                    if is_legacy:
                        if is_super:
                            txt = text_extractor.SUPERSCRIPT_MAP.get(c, c)
                        else:
                            # Char-level mapping; sequence-level fixes are applied after cells are joined.
                            txt = char_map.get(c, c)
                    else:
                        txt = c
                    x0, y0, x1, y1 = ch["bbox"]
                    out.append(CharUnit(x0, x1, y0, y1, txt, order))
                    order += 1
    return out


def group_chars_by_row(chars: List[CharUnit], y_tol: float = 3.0) -> List[RowGroup]:
    chars = [c for c in chars if TOP_SKIP <= ((c.y0 + c.y1) / 2.0) <= BOTTOM_SKIP]
    chars.sort(key=lambda c: ((c.y0 + c.y1) / 2.0, c.x0))
    groups: List[RowGroup] = []
    for c in chars:
        yc = (c.y0 + c.y1) / 2.0
        # Ignore isolated tiny spaces outside content.
        if c.text.isspace() and c.x0 < 80:
            continue
        if not groups or abs(groups[-1].y - yc) > y_tol:
            groups.append(RowGroup(yc, [c]))
        else:
            groups[-1].chars.append(c)
            # Running average improves grouping when superscripts sit higher.
            groups[-1].y = (groups[-1].y * (len(groups[-1].chars) - 1) + yc) / len(groups[-1].chars)
    return groups


def row_text_and_positions(row: RowGroup) -> Tuple[str, List[float]]:
    chars = sorted(row.chars, key=lambda c: c.order)
    return "".join(c.text for c in chars), [c.x0 for c in chars]


def detect_item_headers(row: RowGroup) -> List[ItemHeader]:
    text, xpos = row_text_and_positions(row)
    # Skip normal prose/page headers.
    if HEADER_RE.search(text):
        return []
    matches = list(ITEM_RE.finditer(text))
    if not matches:
        return []
    headers: List[ItemHeader] = []
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        gloss = normalize_text(text[m.end():end])
        try:
            number = int(m.group(1))
        except ValueError:
            continue
        # Only accept plausible word-list item headers.
        if not 1 <= number <= 210:
            continue
        x = xpos[start] if start < len(xpos) else 0.0
        headers.append(ItemHeader(number, gloss, x))
    # Avoid treating a numbered text sentence as a word-list header. Multi-list headers
    # almost always start in the table region; single-list items do too.
    headers = [h for h in headers if h.x >= 45.0]
    return headers


def get_code(row: RowGroup, valid_codes: Iterable[str]) -> Optional[str]:
    left = "".join(c.text for c in sorted(row.chars, key=lambda c: c.order) if c.x0 < 82.0)
    left = normalize_text(left)
    for code in valid_codes:
        if re.fullmatch(code, left):
            return code
    return None


def cells_by_column(row: RowGroup, starts: List[float], seq_map: Dict[str, str], min_x: float = 82.0) -> List[str]:
    """Split a row into cells using column start x coordinates.

    Character x positions are assigned to the latest column whose start has been
    reached. This deliberately splits visually fused PyMuPDF spans at the printed
    column starts.
    """
    if not starts:
        return []
    starts = sorted(starts)
    cells: List[List[CharUnit]] = [[] for _ in starts]
    for c in sorted(row.chars, key=lambda c: c.order):
        if c.x0 < min_x:
            continue
        # Use a small negative tolerance because glyphs may begin just before the nominal column.
        idx = 0
        for i, st in enumerate(starts):
            if c.x0 >= st - 4.0:
                idx = i
        # Do not let chars far to the left of the first column become content.
        if c.x0 < starts[0] - 8.0:
            continue
        cells[idx].append(c)
    values = []
    for cell in cells:
        raw = "".join(c.text for c in sorted(cell, key=lambda c: c.order))
        # Apply sequence-level fixes after joining.
        for src in sorted(seq_map, key=len, reverse=True):
            raw = raw.replace(src, seq_map[src])
        values.append(normalize_text(raw))
    return values


def append_cell(existing: str, addition: str) -> str:
    addition = normalize_text(addition)
    if not addition:
        return existing
    if not existing:
        return addition
    # Preserve slash-separated alternatives without introducing line breaks.
    return normalize_text(existing + " " + addition)



def fix_gloss_fragments(gloss: str) -> str:
    """Repair a few English glosses split by the PDF column boundary."""
    replacements = {
        "cauliflow er": "cauliflower",
        "one hundr ed": "one hundred",
        "bite s": "bites",
        "half amoon": "half a moon",
    }
    for a, b in replacements.items():
        gloss = gloss.replace(a, b)
    return normalize_text(gloss)

def printed_page_number(page: fitz.Page) -> Optional[str]:
    # Printed page number is usually near the top left or top right.
    txt = page.get_text("text")
    m = re.search(r"^\s*(\d{1,3})\s*$", txt, flags=re.MULTILINE)
    return m.group(1) if m else None


def parse_multi_section(pdf: fitz.Document, section: str, spec: dict, seq_map: Dict[str, str], char_map: Dict[str, str]) -> List[dict]:
    rows_out: List[dict] = []
    valid_codes = list(spec["locations"].keys())
    loc_meta = spec["locations"]

    current_headers: List[ItemHeader] = []
    current_starts: List[float] = []
    current_code: Optional[str] = None
    current_row_indices: Dict[int, int] = {}
    seen_code_since_header = False

    for pdf_page in spec["pdf_pages"]:
        page = pdf[pdf_page - 1]
        printed = printed_page_number(page)
        groups = group_chars_by_row(char_units_from_page(page, seq_map, char_map))
        for rg in groups:
            raw_text = normalize_text(rg.text)
            if not raw_text:
                continue
            if HEADER_RE.search(raw_text) and not ITEM_RE.search(raw_text):
                continue
            # Item header row starts a new 1-3 column block.
            headers = detect_item_headers(rg)
            if headers:
                current_headers = headers
                current_starts = [h.x for h in headers]
                current_code = None
                current_row_indices = {}
                seen_code_since_header = False
                continue
            if not current_headers:
                continue
            code = get_code(rg, valid_codes)
            # Header gloss continuation line, e.g. page 224 "Listen!" / "Look!".
            if code is None and not seen_code_since_header and current_headers:
                conts = cells_by_column(rg, current_starts, seq_map)
                if any(conts):
                    for i, txt in enumerate(conts[: len(current_headers)]):
                        if txt:
                            current_headers[i].gloss = append_cell(current_headers[i].gloss, txt)
                    continue
            if code is not None:
                seen_code_since_header = True
                current_code = code
                values = cells_by_column(rg, current_starts, seq_map)
                current_row_indices = {}
                for i, header in enumerate(current_headers):
                    form = values[i] if i < len(values) else ""
                    loc_name, village, rel = loc_meta[code]
                    out = {
                        "section": section,
                        "wordlist_id": spec["wordlist_id"],
                        "wordlist_title": spec["title"],
                        "pdf_page": pdf_page,
                        "printed_page": printed or "",
                        "location_code": code,
                        "location_name": loc_name,
                        "village": village,
                        "reliability": rel,
                        "item_number": header.number,
                        "gloss": normalize_text(header.gloss),
                        "form": form,
                    }
                    current_row_indices[i] = len(rows_out)
                    rows_out.append(out)
                continue
            # Data continuation row: no code, but belongs to previous language row.
            if current_code is not None and current_row_indices:
                values = cells_by_column(rg, current_starts, seq_map)
                if any(values):
                    for i, val in enumerate(values[: len(current_headers)]):
                        if val and i in current_row_indices:
                            idx = current_row_indices[i]
                            rows_out[idx]["form"] = append_cell(rows_out[idx]["form"], val)
                continue
    return rows_out


def parse_single_numbered_section(pdf: fitz.Document, section: str, spec: dict, seq_map: Dict[str, str], char_map: Dict[str, str]) -> List[dict]:
    """Parse the numbered Ushojo word list.

    This section is two vertical columns. Each item consists of a numbered gloss
    followed by its form. Coordinates are used to separate the gloss and form
    even when PyMuPDF returns them as one textual line.
    """
    rows_out: List[dict] = []
    code = list(spec["locations"].keys())[0]
    loc_name, village, rel = spec["locations"][code]

    # (gloss/item column min, form column start, right bound)
    columns = [(45.0, 111.0, 190.0), (198.0, 263.0, 345.0)]

    for pdf_page in spec["pdf_pages"]:
        page = pdf[pdf_page - 1]
        printed = printed_page_number(page)
        groups = group_chars_by_row(char_units_from_page(page, seq_map, char_map))
        for col_min, form_start, col_max in columns:
            current: Optional[dict] = None
            for rg in groups:
                cell_chars = [c for c in rg.chars if col_min <= c.x0 < col_max]
                if not cell_chars:
                    continue
                raw = normalize_text("".join(c.text for c in sorted(cell_chars, key=lambda c: c.order)))
                if not raw or HEADER_RE.search(raw):
                    continue

                left_chars = [c for c in cell_chars if c.x0 < form_start - 3.0]
                right_chars = [c for c in cell_chars if c.x0 >= form_start - 3.0]
                left_text = normalize_text("".join(c.text for c in sorted(left_chars, key=lambda c: c.order)))
                right_text = normalize_text("".join(c.text for c in sorted(right_chars, key=lambda c: c.order)))

                m = re.match(r"^(\d{1,3})\.\s*(.*)$", left_text)
                if m and 1 <= int(m.group(1)) <= 210:
                    if current is not None:
                        rows_out.append(current)
                    num = int(m.group(1))
                    gloss = normalize_text(m.group(2))
                    form = right_text
                    # If a long English gloss crosses into the form column, the
                    # right side can look like "ed pož bi" or
                    # "hungry beṣ̌ɛˈlɑlo". Move the initial ASCII-only token(s)
                    # back to the gloss, but only when a non-ASCII phonetic form
                    # remains. ASCII-only forms such as "du" must stay forms.
                    if form:
                        toks = form.split()
                        prefix = []
                        while toks and not re.search(r"[^A-Za-z0-9(),;’'\-!?]", toks[0]):
                            prefix.append(toks.pop(0))
                        if prefix and toks:
                            gloss = append_cell(gloss, " ".join(prefix))
                            form = normalize_text(" ".join(toks))
                    current = {
                        "section": section,
                        "wordlist_id": spec["wordlist_id"],
                        "wordlist_title": spec["title"],
                        "pdf_page": pdf_page,
                        "printed_page": printed or "",
                        "location_code": code,
                        "location_name": loc_name,
                        "village": village,
                        "reliability": rel,
                        "item_number": num,
                        "gloss": gloss,
                        "form": form,
                    }
                else:
                    if current is None:
                        continue
                    # If there is material in the form column, append it to the form.
                    # Otherwise, it is usually a wrapped gloss line such as item 180 "many".
                    if right_text:
                        current["form"] = append_cell(current["form"], right_text)
                    elif left_text:
                        if current.get("form"):
                            current["form"] = append_cell(current["form"], left_text)
                        else:
                            current["gloss"] = append_cell(current["gloss"], left_text)
            if current is not None:
                rows_out.append(current)
    # Deduplicate rows that may appear due to broad column overlap.
    dedup: Dict[Tuple[str, int, str], dict] = {}
    for r in rows_out:
        key = (r["section"], int(r["item_number"]), r["location_code"])
        if key not in dedup or len(r.get("form", "")) > len(dedup[key].get("form", "")):
            dedup[key] = r
    return sorted(dedup.values(), key=lambda r: int(r["item_number"]))

def parse_single_pairs_section(pdf: fitz.Document, section: str, spec: dict, seq_map: Dict[str, str], char_map: Dict[str, str]) -> List[dict]:
    """Parse the unnumbered Ushojo supplementary word list.

    The section is two vertical columns of gloss/form pairs. A small number of
    entries have continuation lines; this parser keeps the sequence as printed.
    """
    rows_out: List[dict] = []
    code = list(spec["locations"].keys())[0]
    loc_name, village, rel = spec["locations"][code]
    item_counter = 1

    for pdf_page in spec["pdf_pages"]:
        page = pdf[pdf_page - 1]
        printed = printed_page_number(page)
        groups = group_chars_by_row(char_units_from_page(page, seq_map, char_map))
        for col_min, col_mid, col_max in [(45.0, 112.0, 190.0), (198.0, 263.0, 345.0)]:
            pending: Optional[dict] = None
            for rg in groups:
                # Skip top headers.
                row_text = normalize_text(rg.text)
                if not row_text or HEADER_RE.search(row_text):
                    continue
                gloss_chars = [c for c in rg.chars if col_min <= c.x0 < col_mid]
                form_chars = [c for c in rg.chars if col_mid <= c.x0 < col_max]
                gloss = normalize_text("".join(c.text for c in sorted(gloss_chars, key=lambda c: c.order)))
                form = normalize_text("".join(c.text for c in sorted(form_chars, key=lambda c: c.order)))
                # Some entries have gloss and form on the same side without reaching col_mid;
                # split when a recognizable form follows the gloss.
                if gloss and not form:
                    m = re.match(r"^(.+?)\s{2,}(.+)$", gloss)
                    if m:
                        gloss, form = normalize_text(m.group(1)), normalize_text(m.group(2))
                if gloss and form:
                    if pending is not None:
                        rows_out.append(pending)
                        pending = None
                    rows_out.append({
                        "section": section,
                        "wordlist_id": spec["wordlist_id"],
                        "wordlist_title": spec["title"],
                        "pdf_page": pdf_page,
                        "printed_page": printed or "",
                        "location_code": code,
                        "location_name": loc_name,
                        "village": village,
                        "reliability": rel,
                        "item_number": item_counter,
                        "gloss": gloss,
                        "form": form,
                    })
                    item_counter += 1
                elif gloss and not form:
                    # Indented gloss-only lines such as "yesterday" in
                    # "day before yesterday" and "a moon" in "fortnight; half
                    # a moon" are continuations of the previous gloss, not new
                    # entries.
                    min_gloss_x = min((c.x0 for c in gloss_chars), default=col_min)
                    if pending is None and rows_out and min_gloss_x > col_min + 8.0:
                        rows_out[-1]["gloss"] = append_cell(rows_out[-1]["gloss"], gloss)
                        continue
                    # New gloss line with form expected on next line.
                    if pending is not None:
                        rows_out.append(pending)
                    pending = {
                        "section": section,
                        "wordlist_id": spec["wordlist_id"],
                        "wordlist_title": spec["title"],
                        "pdf_page": pdf_page,
                        "printed_page": printed or "",
                        "location_code": code,
                        "location_name": loc_name,
                        "village": village,
                        "reliability": rel,
                        "item_number": item_counter,
                        "gloss": gloss,
                        "form": "",
                    }
                    item_counter += 1
                elif form and pending is not None:
                    pending["form"] = append_cell(pending["form"], form)
            if pending is not None:
                rows_out.append(pending)
    return rows_out


def parse_all(pdf_path: Path, map_path: Optional[Path]) -> Tuple[List[dict], List[dict]]:
    seq_map, char_map = text_extractor.load_map(map_path)
    pdf = fitz.open(pdf_path)
    rows: List[dict] = []
    for sec, spec in SECTION_SPECS.items():
        if spec["kind"] == "multi":
            rows.extend(parse_multi_section(pdf, sec, spec, seq_map, char_map))
        elif spec["kind"] == "single_numbered":
            rows.extend(parse_single_numbered_section(pdf, sec, spec, seq_map, char_map))
        elif spec["kind"] == "single_pairs":
            rows.extend(parse_single_pairs_section(pdf, sec, spec, seq_map, char_map))
    cleaned_rows: List[dict] = []
    for r in rows:
        r["gloss"] = fix_gloss_fragments(r.get("gloss", ""))
        r["form"] = normalize_text(r.get("form", ""))
        # C.2 has a couple of indented gloss continuations that may appear as
        # empty-form rows depending on grouping. Merge them into the previous row.
        if r["section"] == "C.2" and not r["form"] and r["gloss"] in {"yesterday", "a moon", "amoon"} and cleaned_rows:
            cleaned_rows[-1]["gloss"] = fix_gloss_fragments(append_cell(cleaned_rows[-1]["gloss"], r["gloss"]))
            continue
        cleaned_rows.append(r)
    rows = cleaned_rows
    locs: List[dict] = []
    for sec, spec in SECTION_SPECS.items():
        for code, (name, village, reliability) in spec["locations"].items():
            locs.append({
                "section": sec,
                "wordlist_id": spec["wordlist_id"],
                "location_code": code,
                "location_name": name,
                "village": village,
                "reliability": reliability,
            })
    return rows, locs


def write_csv(path: Path, rows: List[dict], fieldnames: List[str], delimiter: str = ",") -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, delimiter=delimiter, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def write_jsonl(path: Path, rows: List[dict]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def make_wide(rows: List[dict]) -> List[dict]:
    # One wide row per (section, item_number, gloss), with location_code columns.
    grouped: Dict[Tuple[str, str, int, str], dict] = {}
    for r in rows:
        key = (r["section"], r["wordlist_id"], int(r["item_number"]), r["gloss"])
        if key not in grouped:
            grouped[key] = {
                "section": r["section"],
                "wordlist_id": r["wordlist_id"],
                "wordlist_title": r["wordlist_title"],
                "item_number": r["item_number"],
                "gloss": r["gloss"],
            }
        grouped[key][r["location_code"]] = r["form"]
    return sorted(grouped.values(), key=lambda r: (r["section"], int(r["item_number"])))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--map", type=Path, default=THIS_DIR / "sildoulosnp_map.csv")
    ap.add_argument("--out-dir", type=Path, default=Path("ssnp_wordlists"))
    args = ap.parse_args(argv)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    rows, locs = parse_all(args.pdf, args.map)

    long_fields = [
        "section", "wordlist_id", "wordlist_title", "pdf_page", "printed_page",
        "location_code", "location_name", "village", "reliability",
        "item_number", "gloss", "form",
    ]
    write_csv(args.out_dir / "ssnp_wordlists_long.csv", rows, long_fields)
    write_csv(args.out_dir / "ssnp_wordlists_long.tsv", rows, long_fields, delimiter="\t")
    write_jsonl(args.out_dir / "ssnp_wordlists_long.jsonl", rows)

    write_csv(args.out_dir / "ssnp_wordlist_locations.csv", locs,
              ["section", "wordlist_id", "location_code", "location_name", "village", "reliability"])

    wide = make_wide(rows)
    all_codes = sorted({r["location_code"] for r in rows})
    wide_fields = ["section", "wordlist_id", "wordlist_title", "item_number", "gloss"] + all_codes
    write_csv(args.out_dir / "ssnp_wordlists_wide.csv", wide, wide_fields)
    write_csv(args.out_dir / "ssnp_wordlists_wide.tsv", wide, wide_fields, delimiter="\t")

    summary = {
        "rows_long": len(rows),
        "rows_wide": len(wide),
        "locations": len(locs),
        "sections": {sec: sum(1 for r in rows if r["section"] == sec) for sec in SECTION_SPECS},
        "outputs": [
            "ssnp_wordlists_long.csv",
            "ssnp_wordlists_long.tsv",
            "ssnp_wordlists_long.jsonl",
            "ssnp_wordlists_wide.csv",
            "ssnp_wordlists_wide.tsv",
            "ssnp_wordlist_locations.csv",
        ],
    }
    (args.out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
