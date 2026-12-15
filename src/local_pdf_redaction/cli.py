"""Command-line interface for Local PDF Redaction."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from .i18n import SUPPORTED_LANGUAGES, Translator, detect_language_from_argv
from .patterns import ALL_RULES, DEFAULT_RULES
from .redactor import (
    EncryptedPDFError,
    OCRError,
    PDFRedactorError,
    redact_pdf,
    scan_pdf,
    write_report,
)


def _load_keywords(
    repeated: Sequence[str] | None, keywords_file: str | None, translator: Translator
) -> list[str]:
    keywords = list(repeated or [])
    if keywords_file:
        path = Path(keywords_file)
        try:
            with path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    value = line.strip()
                    if value and not value.startswith("#"):
                        keywords.append(value)
        except OSError as exc:
            raise PDFRedactorError(
                translator.get("err_keywords_file", path=path, error=exc)
            ) from exc
    return keywords


def _build_parser(translator: Translator) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdf-redact",
        description=translator.get("app_description"),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("input", nargs="?", help=translator.get("arg_input"))
    parser.add_argument("-o", "--output", help=translator.get("arg_output"))
    parser.add_argument("--rules", help=translator.get("arg_rules"))
    parser.add_argument(
        "--lang",
        choices=["auto", *SUPPORTED_LANGUAGES.keys()],
        default="auto",
        help=translator.get("arg_lang"),
    )
    parser.add_argument(
        "--keyword",
        action="append",
        help=translator.get("arg_keyword"),
    )
    parser.add_argument(
        "--keywords-file",
        help=translator.get("arg_keywords_file"),
    )
    parser.add_argument("--report", help=translator.get("arg_report"))
    parser.add_argument(
        "--ocr",
        action="store_true",
        help=translator.get("arg_ocr"),
    )
    parser.add_argument(
        "--ocr-lang",
        default="eng",
        help=translator.get("arg_ocr_lang"),
    )
    parser.add_argument(
        "--ocr-dpi",
        type=int,
        default=300,
        help=translator.get("arg_ocr_dpi"),
    )
    parser.add_argument(
        "--ocr-all-pages",
        action="store_true",
        help=translator.get("arg_ocr_all_pages"),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=translator.get("arg_dry_run"),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help=translator.get("arg_force"),
    )
    parser.add_argument(
        "--list-rules",
        action="store_true",
        help=translator.get("arg_list_rules"),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"local-pdf-redaction {__version__}",
        help=translator.get("arg_version"),
    )
    return parser


def _print_warnings(warnings: Sequence[str], translator: Translator) -> None:
    for warning in warnings:
        if warning.startswith("ocr_used:"):
            page = warning.split(":", 1)[1]
            print(f"[i] {translator.get('msg_ocr_page', page=page)}")
        elif warning.startswith("scanned_or_image_page:"):
            page = warning.split(":", 1)[1]
            print(f"[!] {translator.get('warn_scanned_page', page=page)}")
        elif warning.startswith("embedded_attachments:"):
            count = warning.split(":", 1)[1]
            print(f"[!] {translator.get('warn_attachments', count=count)}")
        else:
            print(f"[!] {warning}")


def main(argv: Sequence[str] | None = None) -> int:
    language = detect_language_from_argv(list(argv) if argv is not None else None)
    translator = Translator(language)
    parser = _build_parser(translator)
    args = parser.parse_args(argv)

    if args.lang and args.lang != "auto":
        translator.set_language(args.lang)

    if args.list_rules:
        print(translator.get("header_rules"))
        for rule in ALL_RULES:
            print(f"  {rule:<18} {translator.get(f'rule_{rule}')}")
        print(f"  {'keyword':<18} {translator.get('rule_keyword')}")
        return 0

    if not args.input:
        parser.print_help(sys.stderr)
        return 2

    input_path = Path(args.input).expanduser().resolve()
    if not input_path.exists():
        print(translator.get("err_input_not_found", path=input_path), file=sys.stderr)
        return 2
    if input_path.is_dir():
        print(translator.get("err_input_is_directory", path=input_path), file=sys.stderr)
        return 2

    rules = [item.strip() for item in (args.rules or "").split(",") if item.strip()]
    if "all" in rules:
        rules = list(ALL_RULES)
    elif not rules:
        rules = list(DEFAULT_RULES)

    unknown_rules = sorted(set(rules) - set(ALL_RULES))
    if unknown_rules:
        print(
            translator.get("err_invalid_rules", rules=", ".join(unknown_rules)),
            file=sys.stderr,
        )
        return 2

    try:
        keywords = _load_keywords(args.keyword, args.keywords_file, translator)
    except PDFRedactorError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    output_path: Path | None = None
    if not args.dry_run:
        if not args.output:
            print(translator.get("err_output_required"), file=sys.stderr)
            return 2
        output_path = Path(args.output).expanduser().resolve()
        if output_path == input_path:
            print(translator.get("err_same_output"), file=sys.stderr)
            return 2
        if output_path.exists() and not args.force:
            print(
                translator.get("msg_output_exists", path=output_path),
                file=sys.stderr,
            )
            return 2

    print(translator.get("msg_scanning", path=input_path))

    try:
        ocr_options = {
            "ocr": args.ocr,
            "ocr_language": args.ocr_lang,
            "ocr_dpi": args.ocr_dpi,
            "ocr_all_pages": args.ocr_all_pages,
        }
        if args.dry_run:
            report = scan_pdf(
                input_path,
                rules,
                keywords,
                translator.language,
                **ocr_options,
            )
        else:
            assert output_path is not None
            report = redact_pdf(
                input_path,
                output_path,
                rules,
                keywords,
                translator.language,
                **ocr_options,
            )
    except EncryptedPDFError:
        print(translator.get("err_encrypted"), file=sys.stderr)
        return 3
    except OCRError as exc:
        print(
            translator.get("err_ocr_failed", error=str(exc)),
            file=sys.stderr,
        )
        return 4
    except PDFRedactorError as exc:
        print(translator.get("err_invalid_pdf", path=input_path), file=sys.stderr)
        if str(exc):
            print(f"    {exc}", file=sys.stderr)
        return 3

    for page in report["pages_detail"]:
        if page["hit_count"]:
            print(
                translator.get(
                    "msg_page_result",
                    page=page["page"],
                    count=page["hit_count"],
                )
            )

    print(
        translator.get(
            "msg_total",
            count=report["total_hits"],
            pages=report["pages"],
        )
    )

    if report["total_hits"] == 0:
        print(translator.get("msg_no_hits"))

    _print_warnings(report.get("warnings", []), translator)

    if args.report:
        report_path = Path(args.report).expanduser().resolve()
        write_report(report, report_path)
        print(translator.get("msg_report_saved", path=report_path))

    if args.dry_run:
        print(translator.get("msg_dry_run"))
    elif output_path:
        print(translator.get("msg_saved", path=output_path))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
