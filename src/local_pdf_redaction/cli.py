"""Command-line interface for Local PDF Redaction."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from .i18n import SUPPORTED_LANGUAGES, Translator, detect_language_from_argv
from .patterns import ALL_RULES, parse_rules
from .redactor import (
    IMAGE_INPUT_EXTENSIONS,
    IMAGE_OUTPUT_EXTENSIONS,
    EncryptedPDFError,
    OCRError,
    PDFRedactorError,
    image_output_extension,
    is_image_path,
    ocr_languages,
    redact_pdf,
    scan_pdf,
    write_report,
)


def _ocr_dpi(value: str) -> int:
    """argparse type that rejects unusable OCR resolutions early."""

    try:
        dpi = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid int value: {value!r}") from exc
    if not 72 <= dpi <= 600:
        raise argparse.ArgumentTypeError(f"OCR DPI must be between 72 and 600, got {dpi}")
    return dpi


def _default_ocr_language() -> str:
    """Pick a useful default from the installed Tesseract language data."""

    available = ocr_languages()
    if not available:
        return "eng"
    if "eng" in available and "chi_sim" in available:
        return "eng+chi_sim"
    for candidate in ("eng", "chi_sim", "chi_tra"):
        if candidate in available:
            return candidate
    return available[0]


def _load_keywords(
    repeated: Sequence[str] | None, keywords_file: str | None, translator: Translator
) -> list[str]:
    keywords = list(repeated or [])
    if keywords_file:
        path = Path(keywords_file)
        try:
            # utf-8-sig drops the BOM that Windows editors add, otherwise the
            # first keyword would never match.
            with path.open("r", encoding="utf-8-sig") as handle:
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
        default=None,
        help=translator.get("arg_ocr_lang"),
    )
    parser.add_argument(
        "--ocr-dpi",
        type=_ocr_dpi,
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
        "--recursive",
        action="store_true",
        help=translator.get("arg_recursive"),
    )
    parser.add_argument(
        "--keep-attachments",
        action="store_true",
        help=translator.get("arg_keep_attachments"),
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


def _print_warnings(
    warnings: Sequence[str], translator: Translator, keep_attachments: bool = False
) -> None:
    for warning in warnings:
        if warning.startswith("ocr_used:"):
            page = warning.split(":", 1)[1]
            print(f"[i] {translator.get('msg_ocr_page', page=page)}")
        elif warning.startswith("scanned_or_image_page:"):
            page = warning.split(":", 1)[1]
            print(f"[!] {translator.get('warn_scanned_page', page=page)}")
        elif warning == "image_input":
            # Already announced before scanning; nothing actionable to print.
            continue
        elif warning.startswith("embedded_attachments:"):
            count = warning.split(":", 1)[1]
            if keep_attachments:
                print(f"[i] {translator.get('msg_attachments_kept', count=count)}")
            else:
                print(f"[!] {translator.get('warn_attachments', count=count)}")
        else:
            print(f"[!] {warning}")


BATCH_EXTENSIONS = {".pdf", *IMAGE_INPUT_EXTENSIONS}


def _collect_batch_files(
    root: Path,
    recursive: bool,
    exclude_dirs: list[Path] | None = None,
) -> list[Path]:
    excluded = [Path(item).resolve() for item in (exclude_dirs or [])]
    iterator = root.rglob("*") if recursive else root.iterdir()
    files: list[Path] = []
    for candidate in iterator:
        if not candidate.is_file():
            continue
        relative = candidate.relative_to(root)
        if any(part.startswith(".") for part in relative.parts):
            continue
        if candidate.suffix.lower() not in BATCH_EXTENSIONS:
            continue
        # Never re-process our own outputs: an output directory placed inside
        # the input directory (or a previous run's files) would otherwise be
        # redacted again on the next run, producing *.redacted.redacted.pdf.
        if ".redacted." in candidate.name.lower():
            continue
        if excluded:
            resolved = candidate.resolve()
            if any(resolved == folder or folder in resolved.parents for folder in excluded):
                continue
        files.append(candidate)
    files.sort(key=lambda item: item.relative_to(root).as_posix().lower())
    return files


def _run_batch(
    args,
    root: Path,
    rules: list[str],
    keywords: list[str],
    translator: Translator,
) -> int:
    """Redact every supported PDF/image in a directory, continuing on errors."""

    # Exclude the output/report directories before deciding what to process,
    # so an output folder inside the input tree is never treated as input.
    excluded_dirs: list[Path] = []
    if args.output:
        excluded_dirs.append(Path(args.output).expanduser().resolve())
    if args.report:
        excluded_dirs.append(Path(args.report).expanduser().resolve())
    files = _collect_batch_files(root, bool(args.recursive), excluded_dirs)
    if not files:
        print(translator.get("msg_batch_empty"), file=sys.stderr)
        return 2

    output_dir: Path | None = None
    if not args.dry_run:
        if not args.output:
            print(translator.get("err_output_required"), file=sys.stderr)
            return 2
        output_dir = Path(args.output).expanduser().resolve()
        if output_dir.exists() and not output_dir.is_dir():
            print(translator.get("err_batch_output_dir"), file=sys.stderr)
            return 2
        output_dir.mkdir(parents=True, exist_ok=True)

    report_dir: Path | None = None
    if args.report:
        report_dir = Path(args.report).expanduser().resolve()
        if report_dir.exists() and not report_dir.is_dir():
            print(translator.get("err_batch_output_dir"), file=sys.stderr)
            return 2
        report_dir.mkdir(parents=True, exist_ok=True)

    ocr_language = args.ocr_lang or _default_ocr_language()
    any_image = any(is_image_path(path) for path in files)
    if args.ocr_lang is None and (any_image or args.ocr or args.ocr_all_pages):
        print(translator.get("msg_ocr_language", language=ocr_language))

    print(
        translator.get(
            "msg_batch_header",
            count=len(files),
            path=str(output_dir) if output_dir else "-",
        )
    )

    ocr_options = {
        "ocr": args.ocr,
        "ocr_language": ocr_language,
        "ocr_dpi": args.ocr_dpi,
        "ocr_all_pages": args.ocr_all_pages,
    }
    succeeded = skipped = failed = 0

    for index, path in enumerate(files, 1):
        relative = path.relative_to(root)
        name = relative.as_posix()
        output_path: Path | None = None
        if not args.dry_run:
            assert output_dir is not None
            if is_image_path(path):
                extension = image_output_extension(path.suffix.lower())
            else:
                extension = ".pdf"
            output_name = f"{path.stem}.redacted{extension}"
            output_path = output_dir / relative.with_name(output_name)
            if output_path.exists() and not args.force:
                print(translator.get("msg_batch_skipped", name=name))
                skipped += 1
                continue

        try:
            if args.dry_run:
                report = scan_pdf(
                    path,
                    rules,
                    keywords,
                    translator.language,
                    **ocr_options,
                )
            else:
                assert output_path is not None
                output_path.parent.mkdir(parents=True, exist_ok=True)
                report = redact_pdf(
                    path,
                    output_path,
                    rules,
                    keywords,
                    translator.language,
                    strip_attachments=not args.keep_attachments,
                    **ocr_options,
                )
        except EncryptedPDFError:
            print(
                translator.get(
                    "msg_batch_failed", name=name, error=translator.get("err_encrypted")
                ),
                file=sys.stderr,
            )
            failed += 1
            continue
        except OCRError as exc:
            print(
                translator.get(
                    "msg_batch_failed",
                    name=name,
                    error=translator.get("err_ocr_failed", error=str(exc)),
                ),
                file=sys.stderr,
            )
            failed += 1
            continue
        except PDFRedactorError as exc:
            print(
                translator.get("msg_batch_failed", name=name, error=str(exc)),
                file=sys.stderr,
            )
            failed += 1
            continue

        succeeded += 1
        print(
            translator.get(
                "msg_batch_item",
                index=index,
                total=len(files),
                name=name,
                count=report["total_hits"],
            )
        )
        if output_path is not None:
            print("  " + translator.get("msg_batch_saved", path=output_path))
        if report_dir is not None:
            report_path = report_dir / relative.parent / f"{path.stem}.redaction-report.json"
            report_path.parent.mkdir(parents=True, exist_ok=True)
            write_report(report, report_path)

    print(
        translator.get(
            "msg_batch_summary",
            ok=succeeded,
            skipped=skipped,
            failed=failed,
        )
    )
    return 0 if failed == 0 else 1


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
    rules = parse_rules(args.rules)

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

    if input_path.is_dir():
        return _run_batch(args, input_path, rules, keywords, translator)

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

        if (
            is_image_path(input_path)
            and output_path.suffix.lower() != ".pdf"
            and output_path.suffix.lower() not in IMAGE_OUTPUT_EXTENSIONS
        ):
            print(
                translator.get(
                    "err_image_output_format", suffix=output_path.suffix or "(none)"
                ),
                file=sys.stderr,
            )
            return 2

    image_input = is_image_path(input_path)
    if image_input:
        print(translator.get("msg_image_input"))

    ocr_language = args.ocr_lang or _default_ocr_language()
    ocr_used = image_input or args.ocr or args.ocr_all_pages
    if args.ocr_lang is None and ocr_used:
        print(translator.get("msg_ocr_language", language=ocr_language))

    print(translator.get("msg_scanning", path=input_path))

    try:
        ocr_options = {
            "ocr": args.ocr,
            "ocr_language": ocr_language,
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
                strip_attachments=not args.keep_attachments,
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
        if ocr_used and "chi_sim" not in ocr_language:
            print(translator.get("msg_no_hits_ocr_hint"))

    _print_warnings(
        report.get("warnings", []), translator, keep_attachments=args.keep_attachments
    )

    residual = report.get("residual") or {}
    if residual.get("total"):
        print(
            translator.get(
                "msg_residual_cleanup",
                attachments=residual.get("attachments_removed", 0),
                outline=residual.get("outline_entries_removed", 0),
                annotations=residual.get("annotations_removed", 0),
                links=residual.get("links_removed", 0),
                forms=residual.get("form_fields_cleared", 0),
            )
        )

    if args.report:
        report_path = Path(args.report).expanduser().resolve()
        write_report(report, report_path)
        print(translator.get("msg_report_saved", path=report_path))

    if args.dry_run:
        print(translator.get("msg_dry_run"))
    elif output_path:
        if is_image_path(input_path) and output_path.suffix.lower() != ".pdf":
            print(translator.get("msg_image_saved", path=output_path))
        else:
            print(translator.get("msg_saved", path=output_path))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
