"""Look up empirical home-win probabilities for every event in one NBA game."""

import argparse
import csv
import sys
from pathlib import Path

from win_probability import WinProbabilityMatrix, evaluate_game_file


def main() -> None:
    project_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, required=True, help="Play-by-play CSV file")
    parser.add_argument("--game-id", required=True, help="gameid value in the CSV")
    parser.add_argument(
        "--model",
        type=Path,
        default=project_dir / "win_probability_matrix.npz",
        help="Path to a matrix created by build_matrix.py",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Optional output CSV path (defaults to standard output)",
    )
    args = parser.parse_args()

    model = WinProbabilityMatrix.load(args.model)
    results = evaluate_game_file(model, args.csv, args.game_id)
    output = args.output.open("w", newline="", encoding="utf-8") if args.output else sys.stdout
    try:
        columns = (
            "period",
            "clock",
            "home_score",
            "away_score",
            "home_win_probability",
            "training_games",
            "description",
        )
        writer = csv.DictWriter(output, fieldnames=columns)
        writer.writeheader()
        for result in results:
            row = result.copy()
            probability = row["home_win_probability"]
            row["home_win_probability"] = (
                "" if probability is None else f"{probability:.6f}"
            )
            writer.writerow(row)
    finally:
        if output is not sys.stdout:
            output.close()


if __name__ == "__main__":
    main()
