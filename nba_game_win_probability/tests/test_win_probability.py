import csv
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from run_nba_api_game import normalize_play_by_play, sample_game_at_interval
from win_probability import (
    WinProbabilityMatrix,
    calculate_excitement,
    calculate_game_excitement,
    evaluate_game_file,
    evaluate_game_records,
    parse_clock,
)


class WinProbabilityMatrixTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.csv_path = Path(self.temp_dir.name) / "pbp_test.csv"
        self._write_games()

    def _write_games(self) -> None:
        columns = [
            "gameid",
            "period",
            "clock",
            "h_pts",
            "a_pts",
            "type",
            "subtype",
            "desc",
        ]
        games = [
            [
                ["g1", "1", "PT12M00.00S", "0", "0", "period", "start", ""],
                ["g1", "1", "PT11M30.00S", "", "", "Shot", "", "same state"],
                ["g1", "1", "PT11M00.00S", "2", "0", "Made Shot", "", "home score"],
                ["g1", "4", "PT00M00.00S", "100", "90", "period", "end", ""],
            ],
            [
                ["g2", "1", "PT12M00.00S", "0", "0", "period", "start", ""],
                ["g2", "1", "PT11M30.00S", "", "", "Shot", "", "same state"],
                ["g2", "1", "PT11M00.00S", "2", "0", "Made Shot", "", "home score"],
                ["g2", "4", "PT00M00.00S", "90", "100", "period", "end", ""],
            ],
            [
                ["incomplete", "1", "PT12M00.00S", "0", "0", "period", "start", ""],
                ["incomplete", "2", "PT00M00.00S", "10", "10", "period", "end", ""],
            ],
        ]
        with self.csv_path.open("w", newline="", encoding="utf-8") as output:
            writer = csv.writer(output)
            writer.writerow(columns)
            for game in games:
                writer.writerows(game)

    def test_exact_state_probability_and_incomplete_game_filter(self) -> None:
        model = WinProbabilityMatrix.fit_csv_files([self.csv_path])

        prediction = model.predict_state(1, 660, 2, 0)
        self.assertEqual(prediction.training_games, 2)
        self.assertAlmostEqual(prediction.home_win_probability, 0.5)
        self.assertEqual(model.training_games, 2)
        self.assertEqual(model.incomplete_games, 1)

    def test_missing_exact_state_uses_neighbor_smoothing(self) -> None:
        model = WinProbabilityMatrix.fit_csv_files([self.csv_path])

        prediction = model.predict_state(1, 600, 2, 0)
        self.assertIsNotNone(prediction.home_win_probability)
        self.assertEqual(prediction.training_games, 0)

    def test_sparse_cell_is_smoothed_using_neighbors_on_both_axes(self) -> None:
        counts = np.zeros((2, 3, 11), dtype=np.uint32)
        wins = np.zeros_like(counts)
        counts[1, 1, 5] = 4
        wins[1, 1, 5] = 1
        counts[1, 1, [4, 6]] = 100
        wins[1, 1, [4, 6]] = [30, 70]
        counts[1, [0, 2], 5] = 100
        wins[1, [0, 2], 5] = [30, 70]
        model = WinProbabilityMatrix(counts, wins, 60, 5, 304)

        prediction = model.predict_state(1, 60, 0, 0)
        self.assertAlmostEqual(prediction.home_win_probability, 0.5, places=2)
        self.assertEqual(prediction.training_games, 4)

    def test_extreme_sparse_margin_uses_smoothing_and_stays_bounded(self) -> None:
        counts = np.zeros((2, 1, 11), dtype=np.uint32)
        wins = np.zeros_like(counts)
        counts[1, 0, 6:9] = 20
        wins[1, 0, 6:9] = [0, 1, 3]
        model = WinProbabilityMatrix(counts, wins, 60, 5, 60)

        prediction = model.predict_state(1, 0, 20, 0)
        self.assertGreaterEqual(prediction.home_win_probability, 0.0)
        self.assertLessEqual(prediction.home_win_probability, 1.0)

    def test_well_sampled_cells_use_same_smoothing_as_sparse_cells(self) -> None:
        counts = np.zeros((2, 1, 11), dtype=np.uint32)
        wins = np.zeros_like(counts)
        counts[1, 0, 5] = 10
        wins[1, 0, 5] = 3
        counts[1, 0, 6] = 100
        wins[1, 0, 6] = 90
        model = WinProbabilityMatrix(counts, wins, 60, 5, 110)

        prediction = model.predict_state(1, 0, 0, 0)
        self.assertGreater(prediction.home_win_probability, 0.8)
        self.assertEqual(prediction.training_games, 10)

    def test_non_tied_final_state_is_certain(self) -> None:
        counts = np.zeros((5, 1, 11), dtype=np.uint32)
        wins = np.zeros_like(counts)
        counts[4, 0, 5] = 100
        counts[4, 0, 6] = 100
        wins[4, 0, 5] = 50
        wins[4, 0, 6] = 100
        model = WinProbabilityMatrix(counts, wins, 10, 5, 200)

        home_won = model.predict_state(4, 0, 1, 0)
        away_won = model.predict_state(4, 0, 0, 1)

        self.assertEqual(home_won.home_win_probability, 1.0)
        self.assertEqual(home_won.training_games, 100)
        self.assertEqual(away_won.home_win_probability, 0.0)

    def test_well_sampled_cell_uses_the_same_neighbor_smoothing(self) -> None:
        counts = np.zeros((2, 1, 11), dtype=np.uint32)
        wins = np.zeros_like(counts)
        counts[1, 0, 5] = 1000
        wins[1, 0, 5] = 300
        counts[1, 0, 6] = 1000
        wins[1, 0, 6] = 900
        model = WinProbabilityMatrix(counts, wins, 60, 5, 2000)

        prediction = model.predict_state(1, 0, 0, 0)

        self.assertEqual(prediction.training_games, 1000)
        self.assertGreater(prediction.home_win_probability, 0.3)
        self.assertLess(prediction.home_win_probability, 0.9)

    def test_saved_matrix_can_be_loaded_and_used_for_game_events(self) -> None:
        model = WinProbabilityMatrix.fit_csv_files([self.csv_path])
        saved_path = Path(self.temp_dir.name) / "matrix.npz"
        model.save(saved_path)
        loaded_model = WinProbabilityMatrix.load(saved_path)

        results = evaluate_game_file(loaded_model, self.csv_path, "g1")
        self.assertEqual(len(results), 4)
        self.assertEqual(results[2]["home_win_probability"], 0.5)
        self.assertEqual(results[2]["training_games"], 2)

    def test_parse_clock(self) -> None:
        self.assertEqual(parse_clock("PT11M45.00S"), 705)

    def test_calculate_excitement_sums_absolute_probability_changes(self) -> None:
        excitement = calculate_excitement([0.5, 0.8, 0.65, 0.65])

        self.assertAlmostEqual(excitement, 45.0)

    def test_calculate_excitement_handles_short_and_invalid_inputs(self) -> None:
        self.assertEqual(calculate_excitement([]), 0.0)
        self.assertEqual(calculate_excitement([0.5]), 0.0)
        with self.assertRaises(ValueError):
            calculate_excitement([0.5, 1.1])

    def test_game_excitement_weights_late_swings_and_rewards_close_finish(self) -> None:
        results = [
            {
                "period": 1,
                "clock": "PT12M00.00S",
                "home_win_probability": 0.5,
            },
            {
                "period": 4,
                "clock": "PT05M00.00S",
                "home_win_probability": 0.7,
            },
            {
                "period": 4,
                "clock": "PT03M00.00S",
                "home_win_probability": 0.6,
            },
            {
                "period": 4,
                "clock": "PT01M00.00S",
                "home_win_probability": 0.5,
            },
            {
                "period": 4,
                "clock": "PT00M00.00S",
                "home_win_probability": 0.5,
            },
        ]

        score = calculate_game_excitement(results)

        self.assertAlmostEqual(score, 546.1995442708)

    def test_game_excitement_keeps_existing_time_weight_for_q4_swings(self) -> None:
        results = [
            {
                "period": 4,
                "clock": "PT05M00.00S",
                "home_win_probability": 0.1,
            },
            {
                "period": 4,
                "clock": "PT04M00.00S",
                "home_win_probability": 0.2,
            },
        ]

        score = calculate_game_excitement(results)

        time_weight = 0.75 * (1 + (2610 / 2640) ** 2)
        self.assertAlmostEqual(score, 10 * time_weight)

    def test_game_excitement_does_not_damp_swings_before_q4(self) -> None:
        results = [
            {
                "period": 1,
                "clock": "PT12M00.00S",
                "home_win_probability": 0.1,
            },
            {
                "period": 1,
                "clock": "PT11M00.00S",
                "home_win_probability": 0.2,
            },
        ]

        score = calculate_game_excitement(results)

        self.assertAlmostEqual(score, 9.375)

    def test_game_excitement_does_not_damp_overtime_swings(self) -> None:
        results = [
            {
                "period": 4,
                "clock": "PT00M00.00S",
                "home_win_probability": 0.1,
            },
            {
                "period": 5,
                "clock": "PT04M00.00S",
                "home_win_probability": 0.2,
            },
        ]

        score = calculate_game_excitement(results)

        time_weight = 0.75 * (1 + (2910 / 2940) ** 2)
        self.assertAlmostEqual(score, 10 * time_weight)

    def test_game_excitement_requires_two_minutes_close_for_bonus(self) -> None:
        results = [
            {
                "period": 4,
                "clock": "PT05M00.00S",
                "home_win_probability": 0.2,
            },
            {
                "period": 4,
                "clock": "PT04M50.00S",
                "home_win_probability": 0.45,
            },
            {
                "period": 4,
                "clock": "PT04M40.00S",
                "home_win_probability": 0.2,
            },
            {
                "period": 4,
                "clock": "PT00M00.00S",
                "home_win_probability": 0.2,
            },
        ]

        score = calculate_game_excitement(results)

        self.assertLess(score, 100.0)

    def test_game_excitement_combines_both_closeness_bonuses(self) -> None:
        results = [
            {
                "period": 4,
                "clock": "PT05M00.00S",
                "home_win_probability": 0.5,
            },
            {
                "period": 4,
                "clock": "PT03M00.00S",
                "home_win_probability": 0.5,
            },
            {
                "period": 4,
                "clock": "PT00M00.00S",
                "home_win_probability": 0.5,
            },
        ]

        score = calculate_game_excitement(results)

        self.assertEqual(score, 325.0)

    def test_game_excitement_rewards_competitive_time_at_inclusive_bounds(self) -> None:
        for probability in (0.25, 0.75):
            with self.subTest(probability=probability):
                results = [
                    {
                        "period": 4,
                        "clock": "PT12M00.00S",
                        "home_win_probability": probability,
                    },
                    {
                        "period": 4,
                        "clock": "PT00M00.00S",
                        "home_win_probability": probability,
                    },
                ]

                self.assertEqual(calculate_game_excitement(results), 300.0)

    def test_game_excitement_does_not_reward_large_advantage(self) -> None:
        for probability in (0.24, 0.76):
            with self.subTest(probability=probability):
                results = [
                    {
                        "period": 4,
                        "clock": "PT12M00.00S",
                        "home_win_probability": probability,
                    },
                    {
                        "period": 4,
                        "clock": "PT00M00.00S",
                        "home_win_probability": probability,
                    },
                ]

                self.assertEqual(calculate_game_excitement(results), 0.0)

    def test_game_excitement_limits_competitive_time_bonus_to_final_12_minutes(self) -> None:
        results = [
            {
                "period": 1,
                "clock": "PT12M00.00S",
                "home_win_probability": 0.75,
            },
            {
                "period": 4,
                "clock": "PT12M00.00S",
                "home_win_probability": 0.76,
            },
            {
                "period": 4,
                "clock": "PT00M00.00S",
                "home_win_probability": 0.76,
            },
        ]

        score = calculate_game_excitement(results)

        self.assertAlmostEqual(score, 0.85546875)

    def test_game_excitement_awards_three_comeback_thresholds(self) -> None:
        results = [
            {
                "period": 1,
                "clock": "PT12M00.00S",
                "home_win_probability": 0.05,
            },
            {
                "period": 4,
                "clock": "PT00M00.00S",
                "home_win_probability": 1.0,
            },
        ]

        score = calculate_game_excitement(results)

        self.assertAlmostEqual(score, 389.0625)

    def test_game_excitement_awards_two_comeback_thresholds(self) -> None:
        results = [
            {
                "period": 1,
                "clock": "PT12M00.00S",
                "home_win_probability": 0.86,
            },
            {
                "period": 4,
                "clock": "PT00M00.00S",
                "home_win_probability": 0.0,
            },
        ]

        score = calculate_game_excitement(results)

        self.assertAlmostEqual(score, 280.625)

    def test_game_excitement_validates_timeline_order_and_probabilities(self) -> None:
        out_of_order = [
            {"period": 4, "clock": "PT01M00.00S", "home_win_probability": 0.5},
            {"period": 4, "clock": "PT02M00.00S", "home_win_probability": 0.6},
        ]
        with self.assertRaises(ValueError):
            calculate_game_excitement(out_of_order)

        invalid_probability = [
            {"period": 4, "clock": "PT01M00.00S", "home_win_probability": 1.1},
        ]
        with self.assertRaises(ValueError):
            calculate_game_excitement(invalid_probability)

    def test_nba_api_rows_normalize_and_keep_chronological_order(self) -> None:
        frame = pd.DataFrame(
            [
                {
                    "gameId": "g1",
                    "actionNumber": 2,
                    "clock": "PT11M00.00S",
                    "period": 1,
                    "scoreHome": "",
                    "scoreAway": "",
                    "description": "miss",
                    "actionType": "Missed Shot",
                    "subType": "Jump Shot",
                },
                {
                    "gameId": "g1",
                    "actionNumber": 1,
                    "clock": "PT12M00.00S",
                    "period": 1,
                    "scoreHome": "0",
                    "scoreAway": "0",
                    "description": "start",
                    "actionType": "period",
                    "subType": "start",
                },
                {
                    "gameId": "g1",
                    "actionNumber": 3,
                    "clock": "PT10M50.00S",
                    "period": 1,
                    "scoreHome": "2",
                    "scoreAway": "0",
                    "description": "made",
                    "actionType": "Made Shot",
                    "subType": "Layup",
                },
            ]
        )

        rows = normalize_play_by_play(frame, "g1")

        self.assertEqual([row["clock"] for row in rows], [
            "PT12M00.00S",
            "PT11M00.00S",
            "PT10M50.00S",
        ])
        self.assertEqual(rows[1]["h_pts"], "")
        self.assertEqual(rows[2]["h_pts"], "2")

    def test_nba_api_rows_use_clock_order_when_action_number_is_out_of_order(self) -> None:
        frame = pd.DataFrame(
            [
                {
                    "gameId": "g1",
                    "actionNumber": 1,
                    "clock": "PT06M41.00S",
                    "period": 1,
                    "scoreHome": "",
                    "scoreAway": "",
                    "description": "later in game",
                    "actionType": "Turnover",
                    "subType": "",
                },
                {
                    "gameId": "g1",
                    "actionNumber": 2,
                    "clock": "PT07M04.00S",
                    "period": 1,
                    "scoreHome": "",
                    "scoreAway": "",
                    "description": "late-inserted event",
                    "actionType": "Missed Shot",
                    "subType": "",
                },
                {
                    "gameId": "g1",
                    "actionNumber": 3,
                    "clock": "PT06M57.00S",
                    "period": 1,
                    "scoreHome": "14",
                    "scoreAway": "10",
                    "description": "score after inserted event",
                    "actionType": "Made Shot",
                    "subType": "",
                },
            ]
        )

        rows = normalize_play_by_play(frame, "g1")

        self.assertEqual(
            [row["desc"] for row in rows],
            [
                "late-inserted event",
                "score after inserted event",
                "later in game",
            ],
        )

    def test_nba_api_normalized_rows_run_through_model(self) -> None:
        model = WinProbabilityMatrix.fit_csv_files([self.csv_path])
        rows = [
            {
                "gameid": "g1",
                "period": 1,
                "clock": "PT12M00.00S",
                "h_pts": "0",
                "a_pts": "0",
            },
            {
                "gameid": "g1",
                "period": 1,
                "clock": "PT11M30.00S",
                "h_pts": "",
                "a_pts": "",
            },
        ]

        results = evaluate_game_records(model, rows, "g1")

        self.assertEqual(len(results), 2)
        self.assertEqual(results[1]["home_score"], 0)
        self.assertEqual(results[1]["away_score"], 0)
        self.assertIsNotNone(results[1]["home_win_probability"])

    def test_interval_sampling_keeps_latest_state_at_each_clock_marker(self) -> None:
        records = [
            {"period": 1, "clock": "PT12M00.00S", "description": "start"},
            {"period": 1, "clock": "PT11M55.00S", "description": "early"},
            {"period": 1, "clock": "PT11M51.00S", "description": "late"},
            {"period": 1, "clock": "PT11M39.00S", "description": "next bin"},
        ]
        results = [
            {
                "period": 1,
                "clock": row["clock"],
                "home_score": score,
                "away_score": 0,
                "description": row["description"],
            }
            for row, score in zip(records, (0, 2, 2, 3))
        ]

        class Model:
            def predict_state(
                self,
                period: int,
                seconds_remaining: float,
                home_score: int,
                away_score: int,
            ) -> SimpleNamespace:
                return SimpleNamespace(
                    home_win_probability=seconds_remaining / 720,
                    training_games=1,
                )

        sampled = sample_game_at_interval(records, results, 10, Model())

        self.assertEqual(sampled[0]["clock"], "PT12M00.00S")
        self.assertEqual(sampled[1]["clock"], "PT11M50.00S")
        self.assertEqual(sampled[1]["home_score"], 2)
        self.assertEqual(sampled[1]["description"], "late")
        self.assertAlmostEqual(sampled[1]["home_win_probability"], 710 / 720)
        self.assertEqual(sampled[1]["training_games"], 1)


if __name__ == "__main__":
    unittest.main()
