import json
from pathlib import Path


def save_report(report: dict, output_path: str) -> Path:
    """Save repository metadata as a JSON report."""
    destination = Path(output_path)

    destination.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with destination.open("w", encoding="utf-8") as file:
        json.dump(
            report,
            file,
            indent=4,
            ensure_ascii=False,
        )

    return destination
