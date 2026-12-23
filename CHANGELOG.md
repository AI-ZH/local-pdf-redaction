# Changelog

## 0.9.2

- **Desktop/Sidecar: keyword-only runs no longer fall back to default rules.** When every rule checkbox was unchecked, the desktop workbench omitted the `rules` field entirely and the server treated that as "use defaults", adding email/phone/ID/bank hits the user had not asked for. The UI now always sends the field (empty when nothing is checked); the server distinguishes a missing field (defaults, for older API clients) from an explicitly empty one (no rules), and rejects a request with neither rules nor keywords.
- **One keyword, one row.** Keyword matching is case-insensitive, so a typed keyword such as `alpha` matches `alpha`, `Alpha` and `ALPHA`. Both the browser workbench and the desktop/Sidecar workbench now group keyword hits by the normalized typed keyword instead of the source casing, collapsing all variants into a single row with the occurrence counter (other rules still group by exact value).
- **Browser workbench: changing checked hits after generating marks the preview/output stale.** The selected-hit signature used to build the preview base and export is recorded; if the selection changes, the download is blocked, the generate button becomes “重新生成脱敏文件（N 处）”, and the preview shows a warning. “应用涂黑并更新文件” with a changed selection now rebuilds the auto-redacted base from the current selection before writing manual boxes, so newly re-checked items are actually redacted instead of only counted in the report. Fixed on both the PDF and image paths.
- **Browser workbench on touch devices: scrolling over the preview no longer draws or gets stuck.** The preview canvas previously used `touch-action: none` and started a manual box on any pointer-down, so a normal thumb swipe neither scrolled the page nor avoided leaving an accidental box. Drawing is now an explicit toggle (“手动画框：开/关”); on coarse-pointer (touch) devices it defaults to off with `touch-action: pan-y` so swipes scroll normally, and turning it on enables drag-to-redact. Mouse users keep immediate drawing as before.
- **CLI batch mode never re-processes its own output.** With `--recursive` and an output directory inside the input directory, a second run picked up the previous `*.redacted.*` files and produced `*.redacted.redacted.pdf`. Output/report directories and `*.redacted.*` files are now skipped when collecting inputs.
- **Image OCR resolution is capped instead of always rendered at the requested DPI.** Raster images are wrapped onto a page whose points equal the source pixel grid (1 px = 1 pt), so rendering at 300 DPI upscaled them ~4.2× per axis (~17× the pixels). Image inputs now render at most 2× the source grid and within a 4096 px / 12 MP budget (effective DPI is derived from the image size), while text PDF pages keep the requested DPI. A 2000×1500 image drops from an 8334×6250 render (≈3.6 s, ~700 MB peak RSS) to 4000×3000 (≈0.4 s, ~130 MB) with the same OCR hits; a 4000×3000 photo renders at native 4000×3000 instead of 16667×12500.

## 0.9.1

- Grouping identical hits in both the browser workbench and the desktop/Sidecar workbench now uses the exact matched value (via opaque per-run group IDs; raw values are never stored on hits or written to reports) instead of the masked display string. Two different emails, phone numbers, or IP addresses that happen to share a mask no longer collapse into one row. Browser IPv4 hits now display `a.b.*.*` masks.
- Keyword input parsing is consistent: browser workbench now accepts Chinese and English commas, semicolons, and newlines (matching desktop/Sidecar), deduplicates entries, and uses a multi-line textarea for pasted lists.
- Browser CN ID validation now strips spaces/hyphens and checks real calendar dates (matching Python), and browser IPv4 validation rejects leading zeros. A Node↔Python parity test locks validator and masking behavior together.
- Browser image export no longer downsamples images larger than 5000px: OCR and preview still use a bounded working canvas to control memory, but exported PNG/JPG files use the original full resolution with proportionally scaled auto and manual redaction rectangles.
- Regenerating after changing selected hits now preserves existing manual touch-ups and includes them in the new export instead of silently clearing them. Unapplied manual boxes are marked with an amber dashed outline until written to the file. PDF manual updates rebuild from the auto-redacted base and only process pages that contain manual boxes.
- Python core (CLI and Sidecar/desktop) native-text matching now uses character-level bounding boxes from `rawdict` instead of whole-word boxes, so a short keyword inside a longer token redacts only the matched characters. Sidecar hit rectangles are merged per match to keep payloads compact.

## 0.9.0

- Browser workbench now provides an in-page preview after generating a redacted image or PDF, so users no longer need to download the file to inspect it.
  - Drag on the preview to paint black rectangles over missed sensitive content; “撤销” removes the last manual box and “清空” removes all.
  - Manual boxes are written only after clicking “应用涂黑并更新文件”. PDF manual boxes use true Redaction annotations (underlying text and image pixels are removed, not just covered); image manual boxes paint pixels and re-encode the image. Download is blocked while manual edits are pending.
  - The masked JSON report records `manual_redactions`; preview rendering and edits stay entirely in the browser.
- Confirmation list fixes: “全选/全部取消” now updates grouped checkboxes correctly after identical hits are collapsed.

## 0.8.2

- Browser workbench and desktop Sidecar confirmation lists now collapse identical hits on the same page into one row, with an occurrence counter such as “出现 3 次”. One checkbox selects or deselects every occurrence of that item, while the selected total and generated output still process all underlying locations.
- Group headings show distinct-item and total-occurrence counts (for example “3 项（共 7 处）”); button and selection labels now use “处” consistently.

## 0.8.1

- Browser workbench and desktop Sidecar now label each keyword hit with the specific keyword that matched (for example 「姓名」 instead of a generic keyword placeholder), so multiple custom keywords can be distinguished in the confirmation list. Rule-based hits remain masked, and exported JSON reports still exclude raw keyword values.
- Desktop Sidecar escapes hit-list fields before rendering and exposes the configured keyword only in the local analysis response used by the UI.

## 0.8.0

- Browser workbench (`docs/studio.html`) now runs OCR entirely in the browser with self-hosted Tesseract.js/WASM (`docs/vendor/tesseract/`: English + Simplified Chinese language data, no CDN or upload).
  - Scanned or image-only PDF pages are rendered at 200 DPI, OCR'd, matched with the same rules, and redacted through PDF Redaction annotations so the underlying image pixels are replaced and covered with black boxes. OCR hits and text-layer hits on the same page are de-duplicated by geometric overlap, so repeated values are still redacted everywhere they appear.
  - The OCR engine and language data load lazily only when a page needs OCR; all assets are local, keeping the page offline-capable after load.
- Browser workbench accepts PNG/JPG/WebP/BMP images: OCR, per-hit confirmation, pixel blacking on Canvas, re-encoding to PNG/JPG without EXIF, and the same masked JSON report (`source_kind: image`).
- Browser UI: OCR toggle (on by default for scanned PDFs, always on for images), OCR progress and page markers, visible warning panel, updated privacy notes and report metadata (`ocr`, `source_kind`, `metadata_cleanup`).
- Docs: README (zh/en) and GitHub Pages updated for browser OCR/image support; corrected the English README claim that the browser build purges attachments/outlines (that remains desktop/CLI).

## 0.7.0

- CLI batch processing: pass a directory as the input (`pdf-redact inbox/ -o out/`) to redact every PDF and supported image in it. Outputs keep the relative layout and use `<stem>.redacted.<ext>`.
  - `--recursive` walks subdirectories; hidden files/folders and unsupported files are ignored.
  - Existing outputs are skipped unless `--force`; a failing file (encrypted, broken, OCR error) does not stop the rest and yields exit code 1 with a succeeded/skipped/failed summary.
  - `--report DIR` writes one `<stem>.redaction-report.json` per input; `--dry-run` scans a folder without `-o`.
- New message keys translated for all 7 locales; README (zh/en) batch usage and roadmap updated.

## 0.6.0

- CLI: `--ocr-lang` now defaults to an automatic choice based on installed language data (`eng+chi_sim` when both exist, then `eng` / `chi_sim` / `chi_tra` / first available), so Chinese screenshots work without extra flags. An OCR zero-hit hint suggests language/DPI options.
- OCR: scanned-page detection now also recognizes a page whose only text is a short header/footer over a page-dominating image (previously such pages were skipped silently).
- Sidecar: expired jobs are swept by a background timer (every 60 s) and job activity refreshes its TTL, so an open job is not purged mid-work.
- Sidecar browser fallback (`--browser`): closing the tab stops the local server after a 2-second grace period; a reload cancels it.
- Sidecar: multipart parsing now splits on CRLF + boundary, so binary uploads containing the boundary marker bytes are no longer truncated.
- Browser workbench: token accepted via query string for `POST` (needed by `sendBeacon`); other endpoints unchanged.

## 0.5.4

- Test-only fix: the EXIF orientation regression test no longer requires OCR language data, so CI passes on machines without tessdata. No runtime changes since 0.5.3.

## 0.5.3

- Fixed EXIF-rotated photos (e.g. phone JPEGs) coming out distorted or sideways: the image is now rendered upright at its real pixel size before OCR and redaction, and the output keeps the upright dimensions.
- Fixed sensitive bookmarks silently surviving when a bookmark with children matched a rule: the subtree is removed with its parent and the outline tree is re-normalized; if rewriting the outline fails, the whole outline is cleared rather than leaving the sensitive title in place.
- Fixed malformed non-ASCII access tokens dropping the connection with a stack trace; they now receive a normal 403 response.
- Fixed failed `/api/analyze` requests leaving a dead job entry in the in-memory job store.
- UI: switching from an image back to a PDF no longer leaves OCR auto-checked.
- Docs: removed “image input” from the roadmap since it shipped in 0.5.0.

## 0.5.2

- Fixed desktop downloads doing nothing: embedded pywebview windows do not handle `<a download>` clicks reliably. The desktop app now exposes a native Save-As bridge; “下载脱敏文件 / 下载 JSON 报告” open the system save dialog and copy the generated file to the chosen location, with the saved path shown in the UI. Browser mode keeps ordinary downloads.
- Added tests for the save bridge (token check, missing job/file, cancel, file copy, report output).

## 0.5.1

- Fixed redaction rectangle merging: word boxes are now merged per detected match instead of across all hits on a page. Tightly spaced adjacent lines (for example phone and email) no longer collapse into one large rectangle that could cover another line's label.
- Added a regression test for adjacent-line hit separation.

## 0.5.0

- Added raster-image input: PNG, JPG/JPEG, WebP, BMP and TIFF files can now be redacted from the CLI, local Sidecar workbench and desktop app. Images have no text layer, so OCR runs automatically and matched regions are burned into the image pixels.
- Image output is re-encoded at the original pixel dimensions (PNG for lossless sources, JPEG for JPEG sources; `.pdf` output is also supported); EXIF/GPS and other source metadata are not carried into the result.
- The web workbench accepts PDF and image uploads, auto-selects OCR for images, reports image-specific metadata cleanup, and downloads `.redacted.png/.jpg` files with the correct MIME type.
- `GET /api/analyze` results and JSON reports now include `kind`/`input_kind` (`pdf` or `image`), image pixel size, and an `image_output`/`metadata_cleanup` section.
- CLI validates image output extensions and prints image-specific progress/success messages.
- Added image redaction tests (wrapping, OCR hit removal, dimensions, encoding, metadata) and upload validation tests.

## 0.4.0

- The Windows desktop build now ships the OCR language data (English, Simplified Chinese, Traditional Chinese), so scanned and image-only PDFs can be recognized and redacted without installing Tesseract separately.
- `--smoke-test` now also checks that bundled OCR data is present and runs a real recognition probe, so a build without working OCR fails before release instead of shipping.
- OCR errors are now explicit: when language data is missing or a requested language is not installed, the message names the missing data and the languages that are available.
- `GET /api/info` now reports OCR availability (`ocr.available`, `ocr.languages`); the browser workbench shows the local OCR status next to the OCR option.
- New tests cover OCR language discovery, missing-data errors, and a real recognition round-trip.

## 0.3.3

- Relicensed the project from MIT to **GNU AGPL-3.0-or-later**, matching the AGPL-3.0/commercial dual licensing of PyMuPDF, MuPDF and MuPDF.js. Internal and personal use stays unrestricted; distributing modified builds or running a public hosted instance now requires publishing source.
- Added `COMMERCIAL.md` documenting the dual-licensing path for closed-source use.
- Updated README badges, website hero/footer copy, the browser workbench notice, and `THIRD_PARTY_NOTICES.md` to match the new license.
- Added a contribution-licensing clause to `CONTRIBUTING.md`.

## 0.3.2

- Added `--smoke-test` to `desktop_app.py`: the packaged app now probes its own Sidecar and exits with a status code, so a build that cannot boot is caught before release.
- The Windows workflow now runs that smoke test against the freshly built exe before attaching it to a release.

## 0.3.1

- Added `.github/workflows/windows-desktop.yml`: pushing a `v*` tag now builds the portable Windows executable on a GitHub-hosted runner and attaches the zip to that release.
- Version bump only; no behavior changes since 0.3.0.

## 0.3.0

- Added residual-content purge: embedded attachments, sensitive outline entries, annotations, credential links and form-field values are removed along with the text layer. `--keep-attachments` keeps attachments when your process requires it.
- Reports now show residual cleanup counts and only file names (no absolute paths).
- Fixed merged redaction rectangles for adjacent glyphs (tolerance-based chaining) and word extraction ordering for PDFs with out-of-order content streams.
- Fixed Chinese ID validation for values with spaces and impossible calendar dates; IPv4 masking now keeps the network prefix.
- Fixed CLI crashes when the output file is locked by another PDF viewer, and wrapped save errors in a readable message.
- Fixed CLI keyword files saved with a UTF-8 BOM by Windows Notepad, and validated `--ocr-dpi` up front.
- Fixed English detection on Chinese Windows locales; added the missing `arg_keep_attachments` / `msg_residual_cleanup` strings across all seven locales.
- Sidecar: temporary job files now expire (`JOB_TTL_SECONDS`) and are deleted on exit; uploads use 0600 permissions.
- Sidecar: added `GET /api/info` and `POST /api/quit` so the desktop window can actually exit, plus a "退出应用" button in browser mode.
- Sidecar: hardened with Host header allowlist (DNS rebinding), CSP and security headers, `%PDF-` magic check, streaming downloads, and a friendlier port-conflict fallback.
- Fixed the "退出应用" button showing in the webview (`hidden` was overridden by `.btn` styling) and the drop zone accepting non-PDF files.
- Added 56 tests (patterns, residual purge, sidecar HTTP, CLI, i18n) for 61 total.

## 0.2.0

- Added token-protected local Sidecar workbench via `pdf-redact-web`.
- Added hit review, selection, redacted PDF download, and JSON report download in the local web UI.
- Added Windows portable desktop application packaging and build script.
- Improved browser studio progress messages for slow WASM loads and long PDF parsing.
- Added desktop download entry points to the website and README.

## 0.1.0

- Initial local-first PDF true redaction CLI.
- Email, Chinese mobile number, Chinese ID card, bank card, IPv4, and URL-credential detectors.
- User-supplied literal keywords and keyword files.
- Masked JSON reports with optional OCR metadata.
- Optional Tesseract OCR for scanned/image-only PDF pages.
- PDF metadata and XMP cleanup.
- Chinese, English, Spanish, French, Arabic, Russian, and Portuguese CLI translations.
- Synthetic sample generator, terminal demo GIF, and automated text-layer/OCR verification tests.
