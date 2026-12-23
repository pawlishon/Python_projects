"""Download one NBA game's play-by-play and calculate its win probabilities."""

import argparse
import csv
from pathlib import Path
from typing import Any

import pandas as pd
from nba_api.stats.endpoints import playbyplayv3

if __package__:
    from .win_probability import (
        WinProbabilityMatrix,
        evaluate_game_records,
        parse_clock,
    )
else:
    from win_probability import (
        WinProbabilityMatrix,
        evaluate_game_records,
        parse_clock,
    )


_API_COLUMNS = {
    "gameId",
    "actionNumber",
    "clock",
    "period",
    "scoreHome",
    "scoreAway",
    "description",
    "actionType",
    "subType",
}


def _text(value: Any) -> str:
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def normalize_play_by_play(
    play_by_play: pd.DataFrame, game_id: str
) -> list[dict[str, object]]:
    """Map NBA Stats PlayByPlayV3 events to the model's canonical row format."""
    missing_columns = _API_COLUMNS.difference(play_by_play.columns)
    if missing_columns:
        raise ValueError(
            "NBA API response is missing required columns: "
            + ", ".join(sorted(missing_columns))
        )
    if play_by_play.empty:
        raise ValueError(f"NBA API returned no play-by-play rows for game {game_id}")

    records: list[dict[str, object]] = []
    for row_number, row in enumerate(
        play_by_play.to_dict(orient="records"), start=1
    ):
        response_game_id = _text(row["gameId"])
        if response_game_id != game_id:
            raise ValueError(
                f"NBA API returned game {response_game_id!r}, expected {game_id!r}"
            )
        clock = _text(row["clock"])
        try:
            period = int(row["period"])
            parse_clock(clock)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Invalid period or clock in NBA API event {row_number}: "
                f"period={row['period']!r}, clock={clock!r}"
            ) from exc

        records.append(
            {
                "gameid": game_id,
                "period": period,
                "clock": clock,
                "h_pts": _text(row["scoreHome"]),
                "a_pts": _text(row["scoreAway"]),
                "type": _text(row["actionType"]),
                "subtype": _text(row["subType"]),
                "desc": _text(row["description"]),
            }
        )
    records.sort(
        key=lambda record: (
            int(record["period"]),
            -parse_clock(str(record["clock"])),
        )
    )
    return records


def download_game_play_by_play(game_id: str, timeout: int = 30) -> pd.DataFrame:
    """Fetch an NBA game using the NBA Stats PlayByPlayV3 endpoint."""
    endpoint = playbyplayv3.PlayByPlayV3(game_id=game_id, timeout=timeout)
    data_frames = endpoint.get_data_frames()
    if not data_frames:
        raise ValueError(f"NBA API returned no data sets for game {game_id}")
    return data_frames[0]


def sample_game_at_interval(
    records: list[dict[str, object]],
    results: list[dict[str, object]],
    interval_seconds: int,
    model: WinProbabilityMatrix,
) -> list[dict[str, object]]:
    """Evaluate the latest known game state at each period clock boundary."""
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be a positive integer")
    if len(records) != len(results):
        raise ValueError("records and results must have the same number of events")

    events_by_period: dict[int, list[tuple[float, dict[str, object]]]] = {}
    for result in results:
        period = int(result["period"])
        seconds_remaining = parse_clock(str(result["clock"]))
        events_by_period.setdefault(period, []).append((seconds_remaining, result))

    samples: list[dict[str, object]] = []
    for period, events in sorted(events_by_period.items()):
        period_length = max(seconds for seconds, _ in events)
        first_marker = (int(period_length) // interval_seconds) * interval_seconds
        for marker in range(first_marker, -1, -interval_seconds):
            eligible = [
                result for seconds, result in events if seconds >= marker
            ]
            if not eligible:
                continue
            sample = dict(eligible[-1])
            sample["clock"] = (
                f"PT{marker // 60:02d}M{marker % 60:02d}.00S"
            )
            prediction = model.predict_state(
                period,
                marker,
                int(sample["home_score"]),
                int(sample["away_score"]),
            )
            sample["home_win_probability"] = prediction.home_win_probability
            sample["training_games"] = prediction.training_games
            samples.append(sample)
    return samples


def _write_results(results: list[dict[str, object]], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    columns = (
        "period",
        "clock",
        "home_score",
        "away_score",
        "home_win_probability",
        "training_games",
        "description",
    )
    with output_path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=columns)
        writer.writeheader()
        for result in results:
            row = result.copy()
            probability = row["home_win_probability"]
            row["home_win_probability"] = (
                "" if probability is None else f"{probability:.6f}"
            )
            writer.writerow(row)


def main() -> None:
    project_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game-id", required=True, help="NBA Stats game ID")
    parser.add_argument(
        "--model",
        type=Path,
        default=project_dir / "win_probability_matrix.npz",
        help="Path to the trained NumPy matrix",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Output CSV path (default: game_<game-id>_win_probabilities.csv)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="NBA Stats request timeout in seconds (default: 30)",
    )
    parser.add_argument(
        "--every-seconds",
        type=int,
        default=10,
        help="Sample one state per clock interval (default: 10 seconds)",
    )
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be a positive number of seconds")
    if args.every_seconds <= 0:
        parser.error("--every-seconds must be a positive number of seconds")

    model = WinProbabilityMatrix.load(args.model)
    play_by_play = download_game_play_by_play(args.game_id, args.timeout)
    records = normalize_play_by_play(play_by_play, args.game_id)
    event_results = evaluate_game_records(model, records, args.game_id)
    results = sample_game_at_interval(
        records, event_results, args.every_seconds, model
    )
    output_path = args.output or project_dir / f"game_{args.game_id}_win_probabilities.csv"
    _write_results(results, output_path)

    print(
        f"Downloaded {len(event_results)} events and sampled "
        f"{len(results)} states at {args.every_seconds}-second intervals "
        f"for game {args.game_id}."
    )
    print(f"Saved results: {output_path}")


if __name__ == "__main__":
    main()
