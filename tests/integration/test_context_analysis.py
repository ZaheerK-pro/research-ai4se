import json
import subprocess
import sys
from pathlib import Path

from caci.context.context_builder import analyze_repository, write_context_report


def _make_repository(root: Path) -> Path:
    package = root / "src" / "tiny"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "helpers.py").write_text(
        "def fetch():\n    return 7\n",
        encoding="utf-8",
    )
    (package / "app.py").write_text(
        "from .helpers import fetch as load\ndef run():\n    return load(), missing()\n",
        encoding="utf-8",
    )
    return root


def test_context_analysis_cli_exports_complete_graph(tmp_path):
    repository = _make_repository(tmp_path / "repo")
    output = tmp_path / "reports" / "context.json"
    script = Path(__file__).resolve().parents[2] / "scripts" / "run_context_analysis.py"

    completed = subprocess.run(
        [
            sys.executable,
            str(script),
            "--repo",
            str(repository),
            "--output",
            str(output),
            "--depth",
            "2",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    report = json.loads(output.read_text(encoding="utf-8"))

    assert "Total files analyzed: 3" in completed.stdout
    assert report["statistics"]["symbols_discovered"] == 2
    assert report["statistics"]["imports_discovered"] == 1
    assert report["graph"]["nodes"]
    assert any(edge["relationship_type"] == "calls" for edge in report["graph"]["edges"])
    assert any(call["resolution_status"] == "unresolved" for call in report["graph"]["calls"])


def test_context_report_writer_is_repeatable(tmp_path):
    repository = _make_repository(tmp_path / "repo")
    result = analyze_repository(repository, depth=2)
    output = tmp_path / "context.json"

    write_context_report(result, output)
    first = output.read_text(encoding="utf-8")
    write_context_report(result, output)

    assert output.read_text(encoding="utf-8") == first


def test_context_analysis_can_bound_generated_contexts(tmp_path):
    repository = _make_repository(tmp_path / "repo")

    result = analyze_repository(repository, depth=2, max_context_targets=0)

    assert result.contexts == ()
    assert result.statistics["symbols_discovered"] == 2
