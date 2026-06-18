# SSNP Volume 1 Unicode and Word-list Extractors

This package extracts clean Unicode from `32836_SSNP01.pdf`, whose phonetic data are stored in the legacy embedded font `SILDoulosNP` without a usable PDF `/ToUnicode` map.

The package has two scripts:

- `extract_ssnp_unicode.py`: span-aware plain-text extraction.
- `extract_ssnp_wordlists.py`: structured table extraction for the word-list appendices.

## Install

```bash
pip install pymupdf pillow
```

`pillow` is only needed for the optional glyph inventory/atlas script.

## Plain Unicode text extraction

```bash
python extract_ssnp_unicode.py 32836_SSNP01.pdf -o 32836_SSNP01_unicode.txt
```

Selected pages:

```bash
python extract_ssnp_unicode.py 32836_SSNP01.pdf --pages 169,238 -o sample_pages.txt
```

## Structured word-list extraction

```bash
python extract_ssnp_wordlists.py 32836_SSNP01.pdf --out-dir wordlists
```

The structured extractor emits:

- `ssnp_wordlists_long.csv` / `.tsv`: one row per `(section, location_code, concept item)`.
- `ssnp_wordlists_long.jsonl`: same data in JSON Lines format.
- `ssnp_wordlists_wide.csv` / `.tsv`: one row per `(section, concept item)`, with location codes as columns.
- `ssnp_wordlist_locations.csv`: location-code metadata.
- `summary.json`: row counts.

The long table columns are:

```text
section, wordlist_id, wordlist_title, pdf_page, printed_page,
location_code, location_name, village, reliability,
item_number, gloss, form
```

Covered sections:

- `B.1` Swat and Dir Kohistan Word Lists, PDF pages 181-198.
- `C.1` Ushojo Word List, PDF pages 215-217.
- `C.2` Ushojo Supplementary Word List, PDF pages 218-220.
- `D.1` Indus Kohistan Word Lists, PDF pages 229-247.

Current row counts from the included run:

```json
{
  "B.1": 1809,
  "C.1": 206,
  "C.2": 179,
  "D.1": 1800
}
```

Example rows from `D.1` item 101 `name`:

```text
KAN,nɑ̃ũ
DUB,nɑ̃ˑũ / nɑ̃
SEO,nɑ̃
PAT,nɑ̃
JIJ,nɑ
CHM,nom
CHJ,nɑũ
GAB,nɑ̃ũ
BAT,nɑ̃
```

## Notes and limitations

The extraction is not OCR. It reads the PDF text layer and rewrites only spans in `SILDoulosNP` / `SILDoulosNPBold` using `sildoulosnp_map.csv`.

The table extractor uses coordinates to split the printed word-list columns. It is suitable for downstream checking and CLDF-style conversion, but entries with unusual wrapping should still be manually spot-checked.

Known deliberate normalizations:

- Legacy nasalization glyphs are converted to Unicode combining tilde and then NFC-normalized where possible.
- Raised small `h`, `w`, and `y` are converted to `ʰ`, `ʷ`, and `ʸ`.
- A few English glosses split by the PDF column boundary are repaired in post-processing, e.g. `one hundr ed` -> `one hundred`.
