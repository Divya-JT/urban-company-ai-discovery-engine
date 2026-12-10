"""Dashboard-export placeholder.

The dashboard will eventually read only derived files from data/export. No
export is generated at scaffold stage.
"""

from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
EXPORT_DIR = ROOT / "data" / "export"
STATUS = "not_started"


def export_dashboard_data(*_args, **_kwargs):
    """Prevent dashboard data generation before the pipeline is approved."""
    raise RuntimeError("Dashboard export is not started because the pipeline has not started.")


def main() -> None:
    print("Dashboard export has not started.")


if __name__ == "__main__":
    main()
