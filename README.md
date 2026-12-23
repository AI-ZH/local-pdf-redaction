# Local PDF Redaction

[简体中文](./README.zh-CN.md) | English

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue)](./LICENSE)
[![Never uploaded](https://img.shields.io/badge/data-never--uploaded-purple)]()
[![Official website](https://img.shields.io/badge/official-website-GitHub%20Pages-2ea44f)](https://ai-zh.github.io/local-pdf-redaction/)
[![Browser workbench](https://img.shields.io/badge/web-PDF%20%26%20image%20redaction-10b981)](https://ai-zh.github.io/local-pdf-redaction/studio.html)

**Permanently remove sensitive text from PDFs — not just draw black boxes over it.**

🌐 Official website: <https://ai-zh.github.io/local-pdf-redaction/>  
🧪 Browser workbench: <https://ai-zh.github.io/local-pdf-redaction/studio.html>

A black rectangle can hide text visually, but the original characters may still remain in the PDF text layer and can be copied, searched, indexed, or extracted. Local PDF Redaction uses PyMuPDF redaction annotations to remove the underlying text, black out affected page pixels, clean document metadata, and produce a machine-readable report.

> ⚠️ This is an early-stage tool. It helps automate redaction but does not guarantee perfect detection. Always manually review the output before sharing a document.

## Browser version

The GitHub Pages site includes a browser-based workbench at [`/studio.html`](https://ai-zh.github.io/local-pdf-redaction/studio.html). It uses self-hosted MuPDF.js/WebAssembly and Tesseract.js/WebAssembly to detect matches, let users confirm them, apply PDF redaction annotations, run OCR on scanned pages, burn image pixels, re-encode images, clean common metadata, and download the result without sending the file to a server.

- Handles selectable-text PDFs, scanned/image-only PDFs (built-in English + Simplified Chinese OCR), and PNG/JPG/WebP/BMP image input.
- After generating, the workbench shows an in-page preview: drag on the preview to paint black rectangles over anything OCR missed, with undo and clear. Only “Apply blackout and update file” writes these manual boxes into the export (true PDF redaction annotations, or image pixels); the report records `manual_redactions`.
- Hit groups merge only exact identical values on a page; keywords accept Chinese/English commas, semicolons, or newlines; images wider than 5000px still export at full original resolution. The Python core (CLI/desktop) uses character-level boxes so sub-word keyword hits do not black out adjacent characters.

- Images are redacted by painting the matched pixels on a Canvas and re-encoding to PNG/JPG, dropping EXIF; the masked JSON report records `source_kind` and OCR usage.
- OCR engine and language data are self-hosted under `docs/vendor/tesseract/` and loaded lazily — no CDN or cloud OCR calls. OCR can miss text depending on scan quality, rotation, and layout; review the exported file manually.
- Batch folders, TIFF input, and deep PDF attachment/form-field cleanup remain in the local Sidecar/desktop build and CLI.

> **License note:** the original project source is provided under the terms in [LICENSE](./LICENSE), but PyMuPDF, MuPDF, and MuPDF.js are distributed under AGPL-3.0/commercial dual licensing. Review those terms—or obtain an Artifex commercial license—before redistributing binaries, offering a hosted service, or using this project in proprietary software.

## Local web app / desktop Sidecar

For large files, batch folders, or deeper attachment/form-field cleanup, run the Python Sidecar:

```bash
pip install -e .
pdf-redact-web
```

It opens a token-protected `http://127.0.0.1` workbench in your browser. Files are processed by the same Python redaction core and are not sent to an external server. In `--browser` fallback mode, closing the tab stops the local server after a ~2 s grace period (a reload cancels it); the “quit” button stops it immediately. Idle jobs are swept hourly. The Windows desktop package is attached to [GitHub Releases](https://github.com/AI-ZH/local-pdf-redaction/releases/latest); it bundles OCR language data (English, Simplified and Traditional Chinese), so scanned PDFs work without installing Tesseract. Build it locally with `scripts/build_windows.ps1`.

## Terminal demo

![Terminal demo: scan and redact a synthetic PDF](./docs/demo-terminal.gif)

## Before / After

The sample below is generated from entirely synthetic data.

| Before | After |
|---|---|
| <img src="./docs/demo-before.svg" alt="PDF before redaction" width="520"> | <img src="./docs/demo-after.svg" alt="PDF after true redaction" width="520"> |

## Features

- **True text-layer redaction**: removes matched text instead of merely covering it.
- **Optional scanned-PDF OCR**: use Tesseract to detect and redact text in image-only pages.
- **Raster image input**: redact PNG/JPG/WebP/BMP/TIFF screenshots and photos. Images are OCR'd automatically, matched regions are burned into the pixels, and output is re-encoded without EXIF/GPS metadata.
- **Runs entirely on your machine**: files never leave your device and it works offline.
- **Built-in detectors**:
  - Email addresses
  - Chinese mainland mobile numbers, including optional `+86`
  - Chinese resident identity card numbers with checksum validation
  - Bank/payment card numbers validated by the Luhn algorithm
  - Optional IPv4 addresses and URLs containing embedded credentials
- **Custom keywords**: redact project codenames, names, case numbers, or any literal term.
- **Masked JSON reports**: reports contain counts and masked examples, not raw secrets.
- **Metadata cleanup**: clears common document metadata and XMP metadata.
- **Multilingual CLI**: `English`, `简体中文`, `Español`, `Français`, `العربية`, `Русский`, `Português`.
- **Safe output handling**: refuses to overwrite the input file and requires `--force` to replace an existing output.
- **Automated tests**: includes text-extraction verification after redaction.

## Supported interface languages

| Code | Language |
|---|---|
| `en` | English |
| `zh-CN` | 简体中文 |
| `es` | Español |
| `fr` | Français |
| `ar` | العربية |
| `ru` | Русский |
| `pt` | Português |

The interface language can be selected with `--lang` or the `PDF_REDACT_LANG` environment variable. PII detection rules are region- and format-specific; the current built-in pack focuses on common global identifiers plus Chinese phone, ID-card, and bank-card formats. Additional country rule packs are planned.

## Installation

### Windows PowerShell

```powershell
git clone https://github.com/AI-ZH/local-pdf-redaction.git
cd local-pdf-redaction

py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e .
```

### macOS / Linux

```bash
git clone https://github.com/AI-ZH/local-pdf-redaction.git
cd local-pdf-redaction

python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

OCR is optional. The Windows desktop build ships its own language data; when using the CLI or the Python Sidecar directly, install Tesseract (language data):

```bash
# Debian/Ubuntu, including Simplified Chinese data
sudo apt install tesseract-ocr tesseract-ocr-chi-sim

# macOS
brew install tesseract tesseract-lang
```

## Quick start

Generate the synthetic sample:

```bash
python examples/create_sample.py
```

Run redaction in Chinese:

```bash
pdf-redact examples/sample-sensitive.pdf \
  -o examples/sample-redacted.pdf \
  --lang zh-CN \
  --keyword PROJECT-ALPHA-2026 \
  --report examples/redaction-report.json \
  --force
```

Dry run without writing a PDF:

```bash
pdf-redact input.pdf --dry-run --lang en
```

Enable every built-in detector:

```bash
pdf-redact input.pdf -o output.pdf --rules all
```

Use a keywords file:

```bash
pdf-redact input.pdf \
  -o output.pdf \
  --keywords-file keywords.txt \
  --report report.json
```

`keywords.txt` is a UTF-8 text file with one term per line. Lines starting with `#` are treated as comments.

Redact a scanned/image-only PDF with OCR:

```bash
pdf-redact scanned.pdf \
  -o scanned-redacted.pdf \
  --ocr \
  --ocr-lang eng+chi_sim \
  --ocr-dpi 300
```

Use `--ocr-all-pages` only when you want OCR even on pages that already have a native text layer.

Redact a screenshot or photo (image input always runs OCR; lossless sources output PNG and JPEG sources output JPG, or use `.pdf` output):

```bash
pdf-redact screenshot.png \
  -o screenshot.redacted.png
```

(`--ocr-lang` can be omitted: `eng+chi_sim` is picked automatically when both language packs are installed.)

Batch-process a whole folder (PDFs and images; outputs are named `<stem>.redacted.<ext>`):

```bash
pdf-redact inbox/ -o out/ --recursive --report reports/
```

Existing outputs are skipped unless `--force` is given; a failing file does not stop the rest, the run ends with a succeeded/skipped/failed summary and exits 1 when any file failed. In batch mode `--report` is treated as a report directory and one `<stem>.redaction-report.json` is written per input.


## CLI options

```text
pdf-redact INPUT -o OUTPUT [options]

--rules LIST          Comma-separated rules, or "all".
--lang CODE           en, zh-CN, es, fr, ar, ru, pt, or auto.
--keyword TEXT        Additional literal keyword; repeatable.
--keywords-file FILE  UTF-8 file containing keywords.
--report FILE         Write a JSON redaction report.
--ocr                 Enable OCR for scanned/image-only pages.
--ocr-lang CODE       Tesseract language(s), e.g. eng or eng+chi_sim.
--ocr-dpi DPI         OCR render DPI (default: 300).
--ocr-all-pages       OCR every page instead of only detected scans.
--dry-run             Scan only; do not write an output PDF.
--recursive           Recurse into subdirectories for directory input.
--force               Overwrite an existing output file.
--keep-attachments    Keep embedded PDF attachments (by default attachments, outline entries,
                      annotations, links and form values containing sensitive data are purged).
--list-rules          Show available detectors.
--version             Show the version.
```

Default rules:

```text
email, phone_cn, id_card_cn, bank_card
```

Optional rules:

```text
ipv4, url_credentials
```

## Report privacy

The JSON report is designed to avoid creating a second leak. It stores:

- input/output file paths;
- page count and hit counts;
- enabled rules;
- warnings;
- masked examples such as `a***@example.com`.

It does **not** store the original matched ID numbers, card numbers, phone numbers, or custom keywords. If you need an internal mapping table, manage it separately and protect it like the original sensitive data.

## How it works

1. Extract page words and coordinates, optionally using Tesseract OCR for scanned pages.
2. Run validated detectors and user keywords.
3. Resolve overlapping matches by priority and match length.
4. Add true redaction annotations over the affected word rectangles.
5. Apply redactions, removing text and blacking out touched image pixels.
6. Clear document metadata and save with garbage collection and compression.
7. Verify the result by extracting text from the generated PDF in tests.

## Current limitations

- **OCR accuracy**: scanned-page detection depends on image quality, rotation, language data, and DPI. OCR misses can still leave sensitive pixels visible, so manually review scanned output.
- **Names and addresses**: these are context-dependent and prone to false positives; use `--keyword` for known terms.
- **Embedded attachments and residual structures**: attachments are deleted by default, and outline entries, annotations, links and form-field values holding sensitive data are purged. Pass `--keep-attachments` only when an attachment is genuinely needed, then review that attachment yourself.
- **Encrypted PDFs**: password-protected files must be decrypted first; password cracking is intentionally unsupported.
- **No absolute guarantee**: PDF generators, embedded fonts, annotations, layers, and attachments can behave differently. Review the output and test extraction yourself.

## Development

Run tests:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Run the CLI without installation:

```bash
PYTHONPATH=src python3 -m local_pdf_redaction --help
```

## Roadmap

- [ ] OCR layout and language-pack improvements
- [x] Built-in browser OCR (English/Chinese) and image-input redaction
- [x] Batch directory processing
- [ ] More regional PII rule packs
- [ ] Reusable redaction templates
- [ ] Desktop drag-and-drop UI
- [ ] DOCX input support
- [ ] Optional local LLM-assisted named-entity review

## Contributing

Issues, detector rules, tests, translations, and documentation improvements are welcome. When adding a detector, include:

1. a small valid positive sample;
2. an invalid look-alike sample;
3. a test proving the output text layer no longer contains the value.

## License

Project source: [GNU AGPL-3.0-or-later](./LICENSE).

This choice is deliberate: PyMuPDF / MuPDF / MuPDF.js are AGPL-3.0 or commercially licensed, so the combined work must be AGPL when you distribute binaries or run it as a network service. The AGPL gives you the freedom to use, study, share and modify this project; if you modify it and let others use it over a network, you must offer them the modified source.

- Personal, internal and research use: unrestricted.
- Distributing a modified build or running a public hosted version: publish your source under the AGPL.
- Embedding it in a closed-source commercial product or service: a commercial license is available — see [COMMERCIAL.md](./COMMERCIAL.md).

Third-party components keep their own licenses; see [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md).
