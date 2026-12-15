# Third-party notices

Local PDF Redaction's own source code is released under the GNU AGPL-3.0-or-later in [LICENSE](./LICENSE).
The project depends on the following third-party components. Their licenses govern those
components, and they affect what you may do when you redistribute the CLI, the Sidecar, the
browser workbench, or the packaged desktop executable.

| Component | Used by | License | Notes |
| --- | --- | --- | --- |
| PyMuPDF (`pymupdf`) | CLI, Sidecar, desktop app | AGPL-3.0 or Artifex commercial | Required for text extraction, redaction and cleanup. |
| MuPDF / MuPDF.js | `docs/studio.html` (browser workbench), `docs/vendor/mupdf/` | AGPL-3.0 or Artifex commercial | The WASM build loaded by the browser page. |
| Tesseract OCR (optional) | `--ocr` mode | Apache-2.0 | Not bundled; the user installs it separately, together with language data (e.g. `chi_sim`, `eng`). |
| pywebview (optional) | `desktop_app.py` | BSD-3-Clause | Desktop window shell for the Sidecar. |
| pythonnet / clr-loader (optional, Windows) | pywebview backend | MIT | Pulled in transitively by pywebview on Windows. |
| PyInstaller (build only) | `scripts/build_windows.ps1` | GPL-2.0 with bootloader exception | Build tool, not shipped as source in the package. |

## What this means in practice

- **Personal or internal use** of the CLI, Sidecar or desktop build is straightforward.
- **Redistributing binaries** that bundle PyMuPDF/MuPDF makes the combined distribution subject to
  AGPL-3.0 (source availability for the whole combined work) unless you hold an Artifex commercial
  license. The GitHub release zips are built and published on that basis: the complete corresponding
  source is this repository, at the matching tag.
- **Offering this as a hosted service** to third parties also falls under the AGPL network clause.
- Because the project itself is AGPL-3.0, the combination with PyMuPDF/MuPDF is license-consistent:
  publishing source under the AGPL satisfies both. No extra permissive-license gymnastics needed.
- If you want a permissively licensed build instead, you would have to remove the PyMuPDF/MuPDF
  dependency and reimplement extraction and redaction on other engines (for example `pypdf` +
  `pdfminer.six` for text, plus your own image-pixel handling). That is a functional downgrade:
  PyMuPDF is what makes true text-layer deletion and intersecting-image pixel handling reliable here.
- If you need closed-source terms, a commercial license for this project is available
  ([COMMERCIAL.md](./COMMERCIAL.md)); for the underlying engine, contact Artifex Software.

Questions about commercial licensing of the underlying engine go to Artifex Software.