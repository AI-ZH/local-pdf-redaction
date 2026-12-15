# Contributing

Thanks for helping improve Local PDF Redaction.

## Development setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest -q
```

On Windows, activate the environment with `.venv\Scripts\Activate.ps1`.

## Adding a detector

Please include:

1. A valid positive example.
2. A similar invalid example that should not match.
3. A redaction test proving the value disappears from the output text layer.
4. Masking behavior suitable for reports.

Detectors should avoid storing raw matches in JSON reports.

## Translation

Copy one file in `src/local_pdf_redaction/locales/` and translate the values. Keep JSON keys unchanged. Language codes follow BCP 47-style names such as `zh-CN` and `pt-BR`.

## Pull requests

- Keep changes focused and describe the privacy problem being solved.
- Add or update tests for behavior changes.
- Do not commit real personal data. Use synthetic fixtures only.
- Note PDF structures that are not covered, such as scanned images or embedded attachments.

## Licensing of contributions

This project is released under the GNU AGPL-3.0-or-later. By sending a pull request you agree that
your contribution is licensed under the same terms. If you cannot accept that, please open an issue
describing the change instead so it can be reimplemented.

