"""Command-line SQLite backup utility."""

from __future__ import annotations

import argparse
from trading_workbench.database import StateStore


def main() -> None:
    parser = argparse.ArgumentParser(description="Back up QuantLab state database")
    parser.add_argument("destination")
    parser.add_argument("--database", default="quantlab_phase2.db")
    args = parser.parse_args()
    destination = StateStore(args.database).backup(args.destination)
    print(destination)


if __name__ == "__main__":
    main()
