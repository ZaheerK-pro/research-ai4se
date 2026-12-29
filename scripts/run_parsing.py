"""Command-line entry point for repository parsing."""

import argparse
from pathlib import Path


def main() -> int:
    """Parse a repository and write its structured parsing report."""
    import sys

    project_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(project_root / "src"))

    from caci.parsing.repository_parser import (
        parse_repository,
        write_parsing_report,
    )

    argument_parser = argparse.ArgumentParser(
        description="Parse repository source files with Tree-sitter."
    )
    argument_parser.add_argument("--repo", required=True, type=Path)
    argument_parser.add_argument(
        "--output",
        type=Path,
        default=Path("results/reports/parsing_report.json"),
    )
    arguments = argument_parser.parse_args()

    report = parse_repository(arguments.repo)
    output_path = write_parsing_report(report, arguments.output)
    print(
        "Parsing completed: "
        f"{report['total_parsed_files']} parsed, "
        f"{report['total_failed_files']} failed, "
        f"{report['total_unsupported_files']} unsupported."
    )
    print(f"Report saved to: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
