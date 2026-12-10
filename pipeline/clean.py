"""Cleaning pipeline placeholder.

Cleaning is intentionally not implemented or executed until Milestone 2 is
approved and the raw-source inventory has been verified.
"""

from __future__ import annotations


STATUS = "not_started"


def clean_records(*_args, **_kwargs):
    """Prevent accidental cleaning before the approved milestone."""
    raise RuntimeError(
        "Cleaning is not started. Verify the raw-source inventory and approve Milestone 2 first."
    )


def main() -> None:
    print("Cleaning pipeline has not started.")


if __name__ == "__main__":
    main()
