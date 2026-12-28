"""Command-line interface for CACI."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="caci",
        description="Context-aware code intelligence for local source repositories.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    scan = subparsers.add_parser("scan", help="Scan repository source files.")
    scan.add_argument("repository", type=Path)
    scan.add_argument(
        "--output",
        type=Path,
        default=Path("results/reports/ingestion_report.json"),
    )

    parse = subparsers.add_parser("parse", help="Parse repository source files.")
    parse.add_argument("repository", type=Path)
    parse.add_argument(
        "--output",
        type=Path,
        default=Path("results/reports/parsing_report.json"),
    )

    context = subparsers.add_parser("context", help="Build repository context graphs.")
    context.add_argument("repository", type=Path)
    context.add_argument(
        "--output",
        type=Path,
        default=Path("results/reports/context_report.json"),
    )
    context.add_argument("--depth", type=int, default=2)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    try:
        if args.command == "scan":
            from caci.ingestion.reporter import save_report
            from caci.ingestion.scanner import scan_repository

            report = scan_repository(str(args.repository))
            output = save_report(report, str(args.output))
            print(f"Scanned {report['total_files']} source files.")
            print(f"Report: {output}")

        elif args.command == "parse":
            from caci.parsing.repository_parser import (
                parse_repository,
                write_parsing_report,
            )

            report = parse_repository(args.repository)
            output = write_parsing_report(report, args.output)
            print(
                f"Parsed {report['total_parsed_files']} files; "
                f"{report['total_failed_files']} failed; "
                f"{report['total_unsupported_files']} unsupported."
            )
            print(f"Report: {output}")

        elif args.command == "context":
            from caci.context.context_builder import (
                analyze_repository,
                write_context_report,
            )

            if args.depth < 0:
                raise ValueError("--depth must be non-negative")
            result = analyze_repository(args.repository, depth=args.depth)
            output = write_context_report(result, args.output)
            print(
                f"Analyzed {result.statistics['files_analyzed']} files and "
                f"{result.statistics['symbols_discovered']} symbols."
            )
            print(f"Report: {output}")

    except (FileNotFoundError, NotADirectoryError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    return 0
