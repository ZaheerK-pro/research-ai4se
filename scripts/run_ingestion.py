import argparse

from caci.ingestion.reporter import save_report
from caci.ingestion.scanner import scan_repository


def main():
    parser = argparse.ArgumentParser(description="Scan a source-code repository.")

    parser.add_argument(
        "--repo",
        required=True,
        help="Path to the repository you want to scan.",
    )

    parser.add_argument(
        "--output",
        default="results/reports/ingestion_report.json",
        help="Path where the JSON report will be saved.",
    )

    args = parser.parse_args()

    report = scan_repository(args.repo)
    output_path = save_report(report, args.output)

    print("\nRepository scan completed.")
    print(f"Repository: {report['repository']}")
    print(f"Total source files: {report['total_files']}")
    print(f"Languages: {report['language_counts']}")
    print(f"Report saved to: {output_path}")


if __name__ == "__main__":
    main()
