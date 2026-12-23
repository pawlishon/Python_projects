"""Empirical NBA home-win probabilities from play-by-play archives."""

from __future__ import annotations

import csv
import math
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np


_CLOCK_PATTERN = re.compile(r"^PT(?P<minutes>\d+)M(?P<seconds>\d+(?:\.\d+)?)S$")
_REQUIRED_COLUMNS = {"gameid", "period", "clock", "h_pts", "a_pts", "type", "subtype"}
_MARGIN_BANDWIDTH = 2.0
_TIME_BANDWIDTH_BINS = 2.0
_COMPETITIVE_TIME_WINDOW_SECONDS = 12 * 60
_COMPETITIVE_MIN_PROBABILITY = 0.25
_COMPETITIVE_MAX_PROBABILITY = 0.75
_COMPETITIVE_SCORE_UNITS_PER_MINUTE = 25.0


@dataclass(frozen=True)
class Prediction:
    home_win_probability: float | None
    training_games: int


def parse_clock(clock: str) -> float:
    """Parse play-by-play clocks formatted like PT11M45.00S into seconds."""
    if not isinstance(clock, str):
        raise ValueError(f"Unsupported clock value: {clock!r}")
    match = _CLOCK_PATTERN.fullmatch(clock.strip())
    if match is None:
        raise ValueError(f"Unsupported clock value: {clock!r}")
    return int(match.group("minutes")) * 60 + float(match.group("seconds"))


def calculate_excitement(probabilities: Iterable[float]) -> float:
    """Sum absolute win-probability changes, returned in percentage points."""
    excitement = 0.0
    previous: float | None = None
    for value in probabilities:
        try:
            probability = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid win probability: {value!r}") from exc
        if not math.isfinite(probability) or not 0.0 <= probability <= 1.0:
            raise ValueError(f"Win probability must be between 0 and 1: {value!r}")
        if previous is not None:
            excitement += abs(probability - previous) * 100.0
        previous = probability
    return excitement


def calculate_game_excitement(
    results: Iterable[Mapping[str, object]],
) -> float:
    """Score weighted swings and game-state bonuses in percentage-point units."""
    timeline = list(results)
    if not timeline:
        return 0.0

    states: list[tuple[int, float, float]] = []
    for result in timeline:
        try:
            period = int(result["period"])
            seconds_remaining = parse_clock(str(result["clock"]))
            probability = float(result["home_win_probability"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Invalid game result in excitement timeline") from exc
        if period < 1:
            raise ValueError(f"Invalid period in excitement timeline: {period}")
        if not math.isfinite(probability) or not 0.0 <= probability <= 1.0:
            raise ValueError(
                f"Win probability must be between 0 and 1: {probability!r}"
            )
        period_length = 720 if period <= 4 else 300
        if seconds_remaining > period_length:
            raise ValueError(
                f"Clock exceeds period length in excitement timeline: "
                f"period={period}, clock={result['clock']!r}"
            )
        elapsed = sum(
            720 if completed_period <= 4 else 300
            for completed_period in range(1, period)
        ) + period_length - seconds_remaining
        states.append((period, elapsed, probability))

    if len(states) < 2:
        weighted_swings = 0.0
    else:
        total_game_seconds = states[-1][1]
        if total_game_seconds <= 0:
            weighted_swings = 0.0
        else:
            weighted_swings = 0.0
            previous_elapsed = states[0][1]
            previous_probability = states[0][2]
            for _, elapsed, probability in states[1:]:
                if elapsed < previous_elapsed:
                    raise ValueError(
                        "Excitement timeline must be in chronological order"
                    )
                midpoint = (previous_elapsed + elapsed) / 2
                elapsed_fraction = midpoint / total_game_seconds
                weight = 0.75 * (1 + elapsed_fraction**2)
                weighted_swings += (
                    abs(probability - previous_probability) * 100 * weight
                )
                previous_elapsed = elapsed
                previous_probability = probability

    final_elapsed = states[-1][1]
    competitive_window_start = max(
        0.0, final_elapsed - _COMPETITIVE_TIME_WINDOW_SECONDS
    )
    competitive_duration = 0.0
    for (_, start, probability), (_, end, _) in zip(states, states[1:]):
        if (
            _COMPETITIVE_MIN_PROBABILITY
            <= probability
            <= _COMPETITIVE_MAX_PROBABILITY
        ):
            competitive_duration += max(
                0.0,
                min(end, final_elapsed) - max(start, competitive_window_start),
            )
    competitive_time_bonus = (
        competitive_duration / 60 * _COMPETITIVE_SCORE_UNITS_PER_MINUTE
    )

    close_window_start = max(0.0, final_elapsed - 300)
    close_duration = 0.0
    for (_, start, probability), (_, end, _) in zip(states, states[1:]):
        if 0.4 <= probability <= 0.6:
            close_duration += max(
                0.0,
                min(end, final_elapsed) - max(start, close_window_start),
            )

    closeness_bonus = 2 * int(close_duration >= 120)
    comeback_bonus = 0
    final_home_probability = states[-1][2]
    if final_home_probability > 0.5:
        winning_probabilities = [
            probability for _, _, probability in states
        ]
    elif final_home_probability < 0.5:
        winning_probabilities = [
            1.0 - probability for _, _, probability in states
        ]
    else:
        winning_probabilities = []

    if winning_probabilities:
        lowest_winning_probability = min(winning_probabilities)
        comeback_bonus = sum(
            lowest_winning_probability <= threshold
            for threshold in (0.20, 0.15, 0.10)
        )

    return (
        weighted_swings
        + competitive_time_bonus
        + closeness_bonus * 100
        + comeback_bonus * 100
    )


def _read_score(
    value: object, previous: int, column: str, game_id: str, line: int
) -> int:
    if value is None:
        return previous
    try:
        text_value = str(value).strip()
        if not text_value:
            return previous
        numeric_value = float(text_value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Invalid {column} score on CSV line {line} in game {game_id}: {value!r}"
        ) from exc
    if not math.isfinite(numeric_value) or not numeric_value.is_integer():
        raise ValueError(
            f"Invalid {column} score on CSV line {line} in game {game_id}: {value!r}"
        )
    return int(numeric_value)


def _iter_game_rows(reader: csv.DictReader[str], path: Path) -> Iterator[list[tuple[int, dict[str, str]]]]:
    current_game_id: str | None = None
    game_rows: list[tuple[int, dict[str, str]]] = []
    seen_game_ids: set[str] = set()

    for line_number, row in enumerate(reader, start=2):
        game_id = (row.get("gameid") or "").strip()
        if not game_id:
            raise ValueError(f"Missing gameid on CSV line {line_number} in {path}")
        if game_id != current_game_id:
            if game_rows:
                yield game_rows
            if game_id in seen_game_ids:
                raise ValueError(f"Game {game_id} is not contiguous in {path}")
            seen_game_ids.add(game_id)
            current_game_id = game_id
            game_rows = []
        game_rows.append((line_number, row))

    if game_rows:
        yield game_rows


def _summarize_game(
    rows: list[tuple[int, dict[str, str]]], bin_seconds: int
) -> tuple[list[tuple[int, int, int]], bool, int, int]:
    states: set[tuple[int, int, int]] = set()
    home_score = 0
    away_score = 0
    last_period = 0
    last_clock = 0.0
    last_type = ""
    last_subtype = ""
    game_id = rows[0][1]["gameid"].strip()

    for line_number, row in rows:
        try:
            period = int(row["period"])
            clock = parse_clock(row["clock"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                f"Invalid period or clock on CSV line {line_number} in game {game_id}"
            ) from exc
        if period < 1:
            raise ValueError(f"Invalid period on CSV line {line_number} in game {game_id}")

        home_score = _read_score(row["h_pts"], home_score, "home", game_id, line_number)
        away_score = _read_score(row["a_pts"], away_score, "away", game_id, line_number)
        states.add((period, int(clock // bin_seconds), home_score - away_score))
        last_period = period
        last_clock = clock
        last_type = (row.get("type") or "").strip().casefold()
        last_subtype = (row.get("subtype") or "").strip().casefold()

    completed = last_type == "period" and last_subtype == "end" and last_period >= 4 and last_clock <= 0
    return (
        list(states),
        completed,
        home_score,
        away_score,
    )


class WinProbabilityMatrix:
    """Exact empirical lookup by period, clock bin, and home score margin."""

    def __init__(
        self,
        counts: np.ndarray,
        home_wins: np.ndarray,
        bin_seconds: int,
        max_margin: int,
        training_games: int,
        incomplete_games: int = 0,
        tied_games: int = 0,
        source_files: tuple[str, ...] = (),
    ) -> None:
        self.counts = counts
        self.home_wins = home_wins
        self.bin_seconds = bin_seconds
        self.max_margin = max_margin
        self.training_games = training_games
        self.incomplete_games = incomplete_games
        self.tied_games = tied_games
        self.source_files = source_files

    @classmethod
    def fit_archive(
        cls, archive_dir: str | Path, bin_seconds: int = 10
    ) -> WinProbabilityMatrix:
        files = sorted(Path(archive_dir).glob("pbp*.csv"))
        return cls.fit_csv_files(files, bin_seconds=bin_seconds)

    @classmethod
    def fit_csv_files(
        cls, csv_files: Iterable[str | Path], bin_seconds: int = 10
    ) -> WinProbabilityMatrix:
        if bin_seconds <= 0:
            raise ValueError("bin_seconds must be a positive integer")
        if int(bin_seconds) != bin_seconds:
            raise ValueError("bin_seconds must be a positive integer")

        files = [Path(path) for path in csv_files]
        if not files:
            raise ValueError("No CSV files were provided")

        state_counts: dict[tuple[int, int, int], list[int]] = {}
        seen_game_ids: set[str] = set()
        training_games = 0
        incomplete_games = 0
        tied_games = 0
        max_period = 0
        max_time_bin = 0
        max_margin = 0

        for path in files:
            with path.open("r", newline="", encoding="utf-8-sig", errors="replace") as source:
                reader = csv.DictReader(source)
                missing_columns = _REQUIRED_COLUMNS.difference(reader.fieldnames or ())
                if missing_columns:
                    missing = ", ".join(sorted(missing_columns))
                    raise ValueError(f"{path} is missing required columns: {missing}")

                for rows in _iter_game_rows(reader, path):
                    game_id = rows[0][1]["gameid"].strip()
                    if game_id in seen_game_ids:
                        raise ValueError(f"Duplicate gameid {game_id} found while training")
                    seen_game_ids.add(game_id)

                    states, completed, home_score, away_score = _summarize_game(
                        rows, int(bin_seconds)
                    )
                    if not completed:
                        incomplete_games += 1
                        continue
                    if home_score == away_score:
                        tied_games += 1
                        continue

                    home_won = int(home_score > away_score)
                    training_games += 1
                    for period, time_bin, margin in states:
                        key = (period, time_bin, margin)
                        outcome_counts = state_counts.setdefault(key, [0, 0])
                        outcome_counts[0] += 1
                        outcome_counts[1] += home_won
                        max_period = max(max_period, period)
                        max_time_bin = max(max_time_bin, time_bin)
                        max_margin = max(max_margin, abs(margin))

        if training_games == 0:
            raise ValueError("No completed, non-tied games were found in the CSV files")

        shape = (max_period + 1, max_time_bin + 1, 2 * max_margin + 1)
        counts = np.zeros(shape, dtype=np.uint32)
        home_wins = np.zeros(shape, dtype=np.uint32)
        for (period, time_bin, margin), (count, wins) in state_counts.items():
            index = margin + max_margin
            counts[period, time_bin, index] = count
            home_wins[period, time_bin, index] = wins

        return cls(
            counts=counts,
            home_wins=home_wins,
            bin_seconds=int(bin_seconds),
            max_margin=max_margin,
            training_games=training_games,
            incomplete_games=incomplete_games,
            tied_games=tied_games,
            source_files=tuple(path.name for path in files),
        )

    def predict_state(
        self,
        period: int,
        seconds_remaining: float,
        home_score: int,
        away_score: int,
    ) -> Prediction:
        if period < 1:
            raise ValueError("period must be at least 1")
        if not math.isfinite(seconds_remaining) or seconds_remaining < 0:
            raise ValueError("seconds_remaining must be a finite, non-negative number")

        time_bin = int(seconds_remaining // self.bin_seconds)
        margin = home_score - away_score
        if period >= 4 and seconds_remaining == 0 and margin != 0:
            exact_count = 0
            if (
                period < self.counts.shape[0]
                and time_bin < self.counts.shape[1]
                and abs(margin) <= self.max_margin
            ):
                exact_count = int(
                    self.counts[period, time_bin, margin + self.max_margin]
                )
            return Prediction(float(margin > 0), exact_count)
        if period >= self.counts.shape[0] or time_bin >= self.counts.shape[1]:
            return Prediction(None, 0)

        exact_count = 0
        if abs(margin) <= self.max_margin:
            index = margin + self.max_margin
            exact_count = int(self.counts[period, time_bin, index])

        probability = self._smooth_probability(
            period, time_bin, margin
        )
        if probability is None:
            return Prediction(None, 0)
        return Prediction(min(1.0, max(0.0, probability)), exact_count)

    def _smooth_probability(
        self, period: int, time_bin: int, margin: int
    ) -> float | None:
        time_indices, margin_indices = np.nonzero(self.counts[period])
        if time_indices.size == 0:
            return None

        margin_distances = margin_indices - self.max_margin - margin
        time_distances = time_indices - time_bin
        log_weights = -0.5 * (
            (margin_distances / _MARGIN_BANDWIDTH) ** 2
            + (time_distances / _TIME_BANDWIDTH_BINS) ** 2
        )
        weights = np.exp(log_weights - np.max(log_weights))
        cell_counts = self.counts[period, time_indices, margin_indices]
        cell_wins = self.home_wins[period, time_indices, margin_indices]
        weighted_games = float(np.dot(weights, cell_counts))
        if weighted_games == 0:
            return None
        probability = float(np.dot(weights, cell_wins)) / weighted_games
        return min(1.0, max(0.0, probability))

    def save(self, path: str | Path) -> None:
        output_path = Path(path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            output_path,
            counts=self.counts,
            home_wins=self.home_wins,
            bin_seconds=np.asarray(self.bin_seconds, dtype=np.int64),
            max_margin=np.asarray(self.max_margin, dtype=np.int64),
            training_games=np.asarray(self.training_games, dtype=np.int64),
            incomplete_games=np.asarray(self.incomplete_games, dtype=np.int64),
            tied_games=np.asarray(self.tied_games, dtype=np.int64),
            source_files=np.asarray(self.source_files, dtype=np.str_),
        )

    @classmethod
    def load(cls, path: str | Path) -> WinProbabilityMatrix:
        with np.load(path, allow_pickle=False) as data:
            return cls(
                counts=data["counts"],
                home_wins=data["home_wins"],
                bin_seconds=int(data["bin_seconds"]),
                max_margin=int(data["max_margin"]),
                training_games=int(data["training_games"]),
                incomplete_games=int(data["incomplete_games"]),
                tied_games=int(data["tied_games"]),
                source_files=tuple(str(name) for name in data["source_files"]),
            )


def evaluate_game_file(
    model: WinProbabilityMatrix, csv_path: str | Path, game_id: str
) -> list[dict[str, object]]:
    """Return one exact-state lookup result for every event in a game."""
    path = Path(csv_path)
    with path.open("r", newline="", encoding="utf-8-sig", errors="replace") as source:
        reader = csv.DictReader(source)
        missing_columns = _REQUIRED_COLUMNS.difference(reader.fieldnames or ())
        if missing_columns:
            missing = ", ".join(sorted(missing_columns))
            raise ValueError(f"{path} is missing required columns: {missing}")
        try:
            return evaluate_game_records(model, reader, game_id)
        except ValueError as exc:
            if str(exc) == f"Game {game_id} was not found":
                raise ValueError(f"{exc} in {path}") from exc
            raise


def evaluate_game_records(
    model: WinProbabilityMatrix,
    records: Iterable[Mapping[str, object]],
    game_id: str,
) -> list[dict[str, object]]:
    """Evaluate canonical play-by-play records for a single game."""
    results: list[dict[str, object]] = []
    home_score = 0
    away_score = 0
    found_game = False

    for line_number, row in enumerate(records, start=1):
        row_game_id = str(row.get("gameid") or "").strip()
        if row_game_id != game_id:
            if found_game:
                break
            continue
        found_game = True
        try:
            period = int(str(row["period"]))
            clock = str(row["clock"])
            seconds_remaining = parse_clock(clock)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                f"Invalid period or clock on record {line_number} in game {game_id}"
            ) from exc
        home_score = _read_score(row.get("h_pts"), home_score, "home", game_id, line_number)
        away_score = _read_score(row.get("a_pts"), away_score, "away", game_id, line_number)
        prediction = model.predict_state(
            period, seconds_remaining, home_score, away_score
        )
        results.append(
            {
                "period": period,
                "clock": clock,
                "home_score": home_score,
                "away_score": away_score,
                "home_win_probability": prediction.home_win_probability,
                "training_games": prediction.training_games,
                "description": row.get("desc", ""),
            }
            )

    if not found_game:
        raise ValueError(f"Game {game_id} was not found")
    return results
