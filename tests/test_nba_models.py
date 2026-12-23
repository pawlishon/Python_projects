import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

import pandas as pd

import nba_models


class BlowoutFlagTests(unittest.TestCase):
    def test_flag_is_inclusive_at_15_and_only_for_final_games(self):
        indexes = [0, 1, 2, 3, 4]
        away_scores = pd.Series([100, 100, 85, 100, None], index=indexes)
        home_scores = pd.Series([86, 85, 100, 80, 80], index=indexes)
        completed_games = pd.Series(
            [True, True, True, False, True], index=indexes
        )

        flags = nba_models.calculate_blowout_flags(
            away_scores, home_scores, completed_games
        )

        self.assertEqual(flags.iloc[0], False)
        self.assertEqual(flags.iloc[1], True)
        self.assertEqual(flags.iloc[2], True)
        self.assertTrue(pd.isna(flags.iloc[3]))
        self.assertTrue(pd.isna(flags.iloc[4]))

    def test_load_email_recipients_strips_blanks_and_duplicates(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            recipients_file = Path(temp_dir) / 'recipients.csv'
            recipients_file.write_text(
                'email\n first@example.com \n\nsecond@example.com\n'
                'first@example.com\n',
                encoding='utf-8',
            )

            recipients = nba_models.load_email_recipients(recipients_file)

        self.assertEqual(
            recipients, ['first@example.com', 'second@example.com']
        )

    @patch.dict(
        'os.environ',
        {
            'NBA_GMAIL_ADDRESS': 'sender@example.com',
            'NBA_GMAIL_APP_PASSWORD': 'test-password',
        },
    )
    @patch('nba_models.smtplib.SMTP')
    def test_email_shows_blowout_as_yes_or_no(self, smtp):
        smtp.return_value.__enter__.return_value = smtp.return_value
        score_df = pd.DataFrame(
            {
                'AWAY': ['Houston Rockets', 'Denver Nuggets'],
                'HOME': ['Phoenix Suns', 'Oklahoma City Thunder'],
                'BLOWOUT_FLAG': [True, False],
            }
        )

        recipients = ['first@example.com', 'second@example.com']
        nba_models.send_results_email(
            score_df, recipients, pd.Timestamp('2026-11-07').date()
        )

        message = smtp.return_value.send_message.call_args.args[0]
        self.assertEqual(
            smtp.return_value.send_message.call_args.kwargs['to_addrs'],
            recipients,
        )
        self.assertEqual(message['To'], 'undisclosed-recipients:;')
        self.assertNotIn('first@example.com', message.as_string())
        plain_text = message.get_body(preferencelist=('plain',)).get_content()
        self.assertIn('Blowout (15+ point margin): Yes', plain_text)
        self.assertIn('Blowout (15+ point margin): No', plain_text)

    @patch.dict(
        'os.environ',
        {
            'NBA_GMAIL_ADDRESS': 'sender@example.com',
            'NBA_GMAIL_APP_PASSWORD': 'test-password',
        },
    )
    @patch('nba_models.smtplib.SMTP')
    def test_email_hides_gamewinner_component(self, smtp):
        smtp.return_value.__enter__.return_value = smtp.return_value
        score_df = pd.DataFrame(
            {
                'AWAY': ['Boston Celtics'],
                'HOME': ['Sacramento Kings'],
                'NBA_API_SCORE': [2],
                'NBA_API_BOX_SCORE': [1],
                'NBA_API_EXCITEMENT': [7.48],
                'GAMEWINNER_COMPONENT': [4],
                'AGGREGATED_RESULT': [14.48],
                'GAME_LABEL': ['Good'],
            }
        )

        nba_models.send_results_email(
            score_df, ['first@example.com'], pd.Timestamp('2026-11-21').date()
        )

        message = smtp.return_value.send_message.call_args.args[0]
        plain_text = message.get_body(preferencelist=('plain',)).get_content()
        html_text = message.get_body(preferencelist=('html',)).get_content()
        self.assertNotIn('GAMEWINNER_COMPONENT', plain_text)
        self.assertNotIn('Gamewinner Component', plain_text)
        self.assertNotIn('GAMEWINNER_COMPONENT', html_text)
        self.assertNotIn('Gamewinner Component', html_text)
        self.assertIn('Combined score: 10.48', plain_text)
        self.assertNotIn('Combined score: 14.48', plain_text)
        self.assertIn('Game quality: Medium', plain_text)


class GameScoreTests(unittest.TestCase):
    @patch('nba_models.scoreboardv3.ScoreboardV3')
    def test_closeness_and_50_point_scorer_values(self, scoreboard):
        scoreboard.return_value.get_data_frames.return_value = [
            pd.DataFrame(),
            pd.DataFrame(
                {
                    'gameId': ['close', 'scorer40', 'scorer50'],
                    'gameCode': [
                        '20261124/AAABBB',
                        '20261124/CCCDDD',
                        '20261124/EEEFFF',
                    ],
                    'gameStatusText': ['Scheduled'] * 3,
                }
            ),
            pd.DataFrame(
                {
                    'gameId': [
                        'close', 'close',
                        'scorer40', 'scorer40',
                        'scorer50', 'scorer50',
                    ],
                    'teamTricode': ['AAA', 'BBB', 'CCC', 'DDD', 'EEE', 'FFF'],
                    'teamCity': ['Away', 'Home'] * 3,
                    'teamName': ['Team', 'Team'] * 3,
                    'score': [100, 95, 100, 80, 100, 80],
                }
            ),
            pd.DataFrame(
                {
                    'gameId': [
                        'close', 'close',
                        'scorer40', 'scorer40',
                        'scorer50', 'scorer50',
                    ],
                    'teamTricode': ['AAA', 'BBB', 'CCC', 'DDD', 'EEE', 'FFF'],
                    'points': [20, 20, 41, 20, 51, 20],
                    'rebounds': [10] * 6,
                    'assists': [5] * 6,
                }
            ),
        ]

        scores = nba_models.run_model_nba_api(
            pd.Timestamp('2026-11-24').date()
        )

        self.assertEqual(scores['MATCH_RESULT'].tolist(), [1, 2, 2])

    def test_game_quality_uses_aggregate_score_thresholds(self):
        self.assertEqual(nba_models.classify_game_quality(9.99), 'Bad')
        self.assertEqual(nba_models.classify_game_quality(10), 'Medium')
        self.assertEqual(nba_models.classify_game_quality(11.99), 'Medium')
        self.assertEqual(nba_models.classify_game_quality(12), 'Good')
        self.assertIsNone(nba_models.classify_game_quality(float('nan')))

    def setUp(self):
        self.player_stats = pd.DataFrame(
            [
                {
                    'points': 20,
                    'fieldGoalsMade': 8,
                    'fieldGoalsAttempted': 15,
                    'freeThrowsMade': 4,
                    'freeThrowsAttempted': 5,
                    'reboundsOffensive': 2,
                    'reboundsDefensive': 5,
                    'steals': 1,
                    'assists': 6,
                    'blocks': 1,
                    'foulsPersonal': 3,
                    'turnovers': 2,
                }
            ]
        )

    def test_game_score_uses_basketball_reference_formula(self):
        score = nba_models.calculate_game_score(self.player_stats)

        self.assertAlmostEqual(score.iloc[0], 17.9)

    def test_box_score_rating_combines_api_stats(self):
        high_game_score = self.player_stats.copy()
        high_game_score.loc[0, 'points'] = 35
        team_stats = pd.DataFrame(
            {
                'fieldGoalsAttempted': [100, 100],
                'threePointersAttempted': [50, 50],
                'freeThrowsAttempted': [32, 10],
            }
        )

        score = nba_models.calculate_nba_api_box_score(
            high_game_score, team_stats, score_margin=3
        )

        self.assertEqual(score, 1)

    @patch('nba_models.run_model_nba_api')
    def test_combined_model_includes_gamewinner_component(self, run_model):
        run_model.return_value = pd.DataFrame(
            {
                'AWAY': ['Houston Rockets'],
                'HOME': ['Phoenix Suns'],
                'MATCH_RESULT': [3],
                'NBA_API_BOX_SCORE': [2],
                'NBA_API_EXCITEMENT': [647.5],
                'GAMEWINNER_COMPONENT': [4],
            }
        )

        result = nba_models.run_all_models(pd.Timestamp('2026-11-07').date())

        self.assertEqual(
            result.loc[0, 'AGGREGATED_RESULT'],
            15.48,
        )
        self.assertEqual(result.loc[0, 'MODELS_AVAILABLE'], 2)
        self.assertEqual(result.loc[0, 'NBA_API_EXCITEMENT'], 6.48)
        self.assertEqual(result.loc[0, 'GAMEWINNER_COMPONENT'], 4)
        run_model.assert_called_once()


class GameWinnerComponentTests(unittest.TestCase):
    @staticmethod
    def event(clock, home_score, away_score, period=4):
        return {
            'period': period,
            'clock': clock,
            'home_score': home_score,
            'away_score': away_score,
        }

    def test_awards_for_winning_lead_taken_from_a_tie_at_ten_seconds(self):
        results = [
            self.event('PT00M10.00S', 95, 95),
            self.event('PT00M08.00S', 97, 95),
            self.event('PT00M00.00S', 97, 95),
        ]

        self.assertEqual(nba_models.calculate_gamewinner_component(results), 4)

    def test_awards_for_away_team_winning_lead_taken_from_behind(self):
        results = [
            self.event('PT00M10.00S', 100, 99),
            self.event('PT00M05.00S', 100, 101),
            self.event('PT00M00.00S', 100, 101),
        ]

        self.assertEqual(nba_models.calculate_gamewinner_component(results), 4)

    def test_does_not_award_for_lead_taken_before_last_ten_seconds(self):
        results = [
            self.event('PT00M11.00S', 97, 95),
            self.event('PT00M10.00S', 97, 95),
            self.event('PT00M00.00S', 97, 95),
        ]

        self.assertEqual(nba_models.calculate_gamewinner_component(results), 0)

    def test_does_not_award_when_winning_team_was_already_ahead(self):
        results = [
            self.event('PT00M10.00S', 95, 93),
            self.event('PT00M05.00S', 97, 94),
            self.event('PT00M00.00S', 97, 94),
        ]

        self.assertEqual(nba_models.calculate_gamewinner_component(results), 0)


if __name__ == '__main__':
    unittest.main()
