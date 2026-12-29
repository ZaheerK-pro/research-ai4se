"""Command-line entry point for repository context analysis."""

import argparse
import sys
from pathlib import Path


def main() -> int:
    """Analyze repository relationships and write a context graph report."""
    project_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(project_root / "src"))

    from caci.context.context_builder import analyze_repository, write_context_report

    parser = argparse.ArgumentParser(description="Build a structural repository context graph.")
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("results/reports/context_report.json"),
    )
    parser.add_argument("--depth", type=int, default=2)
    arguments = parser.parse_args()

    result = analyze_repository(arguments.repo, depth=arguments.depth)
    output_path = write_context_report(result, arguments.output)
    for label, key in (
        ("Total files analyzed", "files_analyzed"),
        ("Total symbols discovered", "symbols_discovered"),
        ("Total imports discovered", "imports_discovered"),
        ("Total resolved dependencies", "resolved_dependencies"),
        ("Total external relationships", "external_relationships"),
        ("Total unresolved relationships", "unresolved_relationships"),
        ("Total graph nodes", "graph_nodes"),
        ("Total graph edges", "graph_edges"),
    ):
        print(f"{label}: {result.statistics[key]}")
    print(f"Context report saved to: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
