"""Build the empirical NBA win-probability matrix from archived play-by-play CSVs."""

import argparse
from pathlib import Path

from win_probability import WinProbabilityMatrix


def main() -> None:
    project_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--archive-dir",
        type=Path,
        default=project_dir / "archive",
        help="Directory containing pbp*.csv files",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=project_dir / "win_probability_matrix.npz",
        help="Path for the compressed NumPy matrix",
    )
    parser.add_argument(
        "--bin-seconds",
        type=int,
        default=10,
        help="Clock resolution in seconds (default: 10)",
    )
    args = parser.parse_args()

    model = WinProbabilityMatrix.fit_archive(args.archive_dir, args.bin_seconds)
    model.save(args.output)
    print(f"Saved matrix: {args.output}")
    print(f"Training games: {model.training_games}")
    print(f"Incomplete games skipped: {model.incomplete_games}")
    print(f"Tied final scores skipped: {model.tied_games}")
    print(f"Clock bin size: {model.bin_seconds} seconds")


if __name__ == "__main__":
    main()
