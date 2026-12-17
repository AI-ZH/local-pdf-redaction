# Vendored browser OCR assets

These files are served as static assets by `docs/studio.html` so the browser workbench can run OCR without a CDN or backend upload.

| File | Package / source | Version | Size |
| --- | --- | --- | ---: |
| `tesseract.min.js` | `tesseract.js` (dist) | 5.1.1 | 66 KB |
| `worker.min.js` | `tesseract.js` (dist) | 5.1.1 | 124 KB |
| `tesseract-core-simd-lstm.wasm.js` | `tesseract.js-core` | 5.1.1 | 3.9 MB |
| `tesseract-core-lstm.wasm.js` | `tesseract.js-core` (non-SIMD fallback) | 5.1.1 | 3.9 MB |
| `eng.traineddata` | `tesseract-ocr/tessdata_fast` | 4.1.0 | 4.1 MB |
| `chi_sim.traineddata` | `tesseract-ocr/tessdata_fast` | 4.1.0 | 2.5 MB |

- Licenses: Tesseract.js and tesseract.js-core are Apache-2.0 (`LICENSE-tesseract.js.md`, `LICENSE-tesseract-core.txt`); tessdata_fast language data is Apache-2.0 (`LICENSE-tessdata.txt`).
- `studio.html` points Tesseract.js at this directory (`workerPath`, `corePath`, `langPath`) and sets `gzip: false`, so the raw `.traineddata` files are loaded directly.
- Only needed for regenerating the assets:

```bash
curl -L -o tesseract.min.js https://cdn.jsdelivr.net/npm/tesseract.js@5.1.1/dist/tesseract.min.js
curl -L -o worker.min.js https://cdn.jsdelivr.net/npm/tesseract.js@5.1.1/dist/worker.min.js
curl -L -o tesseract-core-simd-lstm.wasm.js https://cdn.jsdelivr.net/npm/tesseract.js-core@5.1.1/tesseract-core-simd-lstm.wasm.js
curl -L -o tesseract-core-lstm.wasm.js https://cdn.jsdelivr.net/npm/tesseract.js-core@5.1.1/tesseract-core-lstm.wasm.js
curl -L -o eng.traineddata https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/eng.traineddata
curl -L -o chi_sim.traineddata https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/chi_sim.traineddata
```
