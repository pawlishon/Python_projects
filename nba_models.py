#!pip install nba_api
import argparse
import csv
import html
import os
from pathlib import Path
import socket
import requests
from nba_api.stats.endpoints import boxscoretraditionalv3, scoreboardv3
import datetime
from email.message import EmailMessage
import pandas as pd
import smtplib
import ssl
import time
import numpy as np
from urllib.error import URLError

from nba_game_win_probability.run_nba_api_game import (
    download_game_play_by_play,
    normalize_play_by_play,
    sample_game_at_interval,
)
from nba_game_win_probability.win_probability import (
    WinProbabilityMatrix,
    calculate_game_excitement,
    evaluate_game_records,
    parse_clock,
)


WIN_PROBABILITY_MATRIX_PATH = (
    Path(__file__).resolve().parent
    / 'nba_game_win_probability'
    / 'win_probability_matrix.npz'
)
EMAIL_RECIPIENTS_PATH = (
    Path(__file__).resolve().parent / 'nba_email_recipients.csv'
)
MAX_NETWORK_ATTEMPTS = 3
NETWORK_RETRY_DELAY_SECONDS = 3


def load_email_recipients(csv_path=EMAIL_RECIPIENTS_PATH):
    with open(csv_path, newline='', encoding='utf-8-sig') as recipients_file:
        reader = csv.DictReader(recipients_file)
        if reader.fieldnames is None:
            raise ValueError(
                f'Email recipients CSV must have an "email" header: {csv_path}'
            )
        email_column = next(
            (
                fieldname
                for fieldname in reader.fieldnames
                if fieldname.strip().casefold() == 'email'
            ),
            None,
        )
        if email_column is None:
            raise ValueError(
                f'Email recipients CSV must have an "email" header: {csv_path}'
            )

        recipients = []
        seen_recipients = set()
        for row in reader:
            recipient = (row.get(email_column) or '').strip()
            if recipient and recipient not in seen_recipients:
                recipients.append(recipient)
                seen_recipients.add(recipient)

    if not recipients:
        raise ValueError(
            f'No email addresses found in recipients CSV: {csv_path}'
        )
    return recipients


def run_with_network_retries(operation_name, operation):
    for attempt in range(1, MAX_NETWORK_ATTEMPTS + 1):
        try:
            return operation()
        except (
            requests.RequestException,
            URLError,
            TimeoutError,
            socket.gaierror,
        ) as error:
            if attempt == MAX_NETWORK_ATTEMPTS:
                raise
            delay = NETWORK_RETRY_DELAY_SECONDS * attempt
            print(
                f'{operation_name} network error on attempt '
                f'{attempt}/{MAX_NETWORK_ATTEMPTS}: {error}. '
                f'Retrying in {delay}s...',
                flush=True,
            )
            time.sleep(delay)


def calculate_nba_game_excitement(
    game_id: str | int, model: WinProbabilityMatrix
) -> float:
    """Calculate a game's probability movement using the saved win matrix."""
    excitement, _ = calculate_nba_game_components(game_id, model)
    return excitement


def calculate_gamewinner_component(
    game_results: list[dict[str, object]],
) -> int:
    """Award four points for a winning lead taken and kept in the final 10s."""
    if not game_results:
        return 0

    final_result = game_results[-1]
    final_margin = int(final_result['home_score']) - int(final_result['away_score'])
    if final_margin == 0:
        return 0

    winner_sign = 1 if final_margin > 0 else -1
    final_period = int(final_result['period'])
    winning_margins = [
        winner_sign * (int(result['home_score']) - int(result['away_score']))
        for result in game_results
    ]

    for index, result in enumerate(game_results):
        if (
            int(result['period']) != final_period
            or parse_clock(str(result['clock'])) > 10
        ):
            continue
        previous_margin = (
            winning_margins[index - 1]
            if index
            else winning_margins[index]
        )
        if (
            previous_margin <= 0
            and winning_margins[index] > 0
            and all(margin > 0 for margin in winning_margins[index:])
        ):
            return 4
    return 0


def calculate_nba_game_components(
    game_id: str | int, model: WinProbabilityMatrix
) -> tuple[float, int]:
    """Calculate probability excitement and the late game-winner component."""
    play_by_play = run_with_network_retries(
        f'NBA play-by-play for game {game_id}',
        lambda: download_game_play_by_play(str(game_id)),
    )
    records = normalize_play_by_play(play_by_play, str(game_id))
    event_results = evaluate_game_records(model, records, str(game_id))
    gamewinner_component = calculate_gamewinner_component(event_results)
    sampled_results = sample_game_at_interval(
        records, event_results, model.bin_seconds, model
    )
    if not sampled_results or any(
        result['home_win_probability'] is None for result in sampled_results
    ):
        raise ValueError(f'No complete win-probability timeline for game {game_id}.')
    return calculate_game_excitement(sampled_results), gamewinner_component


def calculate_game_score(player_stats: pd.DataFrame) -> pd.Series:
    """Calculate Basketball-Reference Game Score from NBA API box-score fields."""
    required_columns = {
        'points',
        'fieldGoalsMade',
        'fieldGoalsAttempted',
        'freeThrowsMade',
        'freeThrowsAttempted',
        'reboundsOffensive',
        'reboundsDefensive',
        'steals',
        'assists',
        'blocks',
        'foulsPersonal',
        'turnovers',
    }
    missing_columns = required_columns.difference(player_stats.columns)
    if missing_columns:
        raise ValueError(
            'NBA API player box score is missing required columns: '
            + ', '.join(sorted(missing_columns))
        )
    if player_stats.empty:
        raise ValueError('NBA API returned no player box-score rows.')

    stats = player_stats[list(required_columns)].apply(
        pd.to_numeric, errors='raise'
    )
    if stats.isna().any().any():
        raise ValueError('NBA API player box score contains missing statistics.')

    return (
        stats['points']
        + 0.4 * stats['fieldGoalsMade']
        - 0.7 * stats['fieldGoalsAttempted']
        - 0.4 * (stats['freeThrowsAttempted'] - stats['freeThrowsMade'])
        + 0.7 * stats['reboundsOffensive']
        + 0.3 * stats['reboundsDefensive']
        + stats['steals']
        + 0.7 * stats['assists']
        + 0.7 * stats['blocks']
        - 0.4 * stats['foulsPersonal']
        - stats['turnovers']
    )


def calculate_nba_api_box_score(
    player_stats: pd.DataFrame,
    team_stats: pd.DataFrame,
    score_margin: int,
) -> int:
    """Apply the former box-score scoring rules to NBA Stats API data."""
    required_team_columns = {
        'fieldGoalsAttempted',
        'threePointersAttempted',
        'freeThrowsAttempted',
    }
    missing_columns = required_team_columns.difference(team_stats.columns)
    if missing_columns:
        raise ValueError(
            'NBA API team box score is missing required columns: '
            + ', '.join(sorted(missing_columns))
        )
    if len(team_stats) != 2:
        raise ValueError(
            'Expected exactly two NBA API team box-score rows; '
            f'received {len(team_stats)}.'
        )

    team_totals = team_stats[list(required_team_columns)].apply(
        pd.to_numeric, errors='raise'
    )
    if team_totals.isna().any().any():
        raise ValueError('NBA API team box score contains missing statistics.')
    field_goal_attempts = team_totals['fieldGoalsAttempted']
    if (field_goal_attempts <= 0).any():
        raise ValueError('NBA API team box score contains no field-goal attempts.')

    max_free_throw_rate = (
        team_totals['freeThrowsAttempted'] / field_goal_attempts
    ).max()
    total_field_goal_attempts = field_goal_attempts.sum()
    three_point_rate = (
        team_totals['threePointersAttempted'].sum()
        / total_field_goal_attempts
    )
    max_game_score = calculate_game_score(player_stats).max()

    score = int(abs(score_margin) < 4)
    score += 2 * int(max_game_score >= 28.2)
    score -= int(max_free_throw_rate > 0.31521739130434784)
    score -= int(three_point_rate > 0.4827586206896552)
    return score


def calculate_blowout_flags(
    away_scores: pd.Series,
    home_scores: pd.Series,
    completed_games: pd.Series,
) -> pd.Series:
    """Return whether each completed game's final margin is at least 15."""
    score_margin = (
        pd.to_numeric(away_scores, errors='coerce')
        - pd.to_numeric(home_scores, errors='coerce')
    ).abs()
    flags = pd.Series(
        pd.NA, index=away_scores.index, dtype='boolean'
    )
    has_final_score = completed_games & score_margin.notna()
    flags.loc[has_final_score] = score_margin.loc[has_final_score] >= 15
    return flags


def run_model_nba_api(match_date: datetime.date) -> pd.DataFrame:
    match_day = match_date.isoformat()
    print(f"Fetching scores for: {match_day}")

    board = scoreboardv3.ScoreboardV3(
        game_date=match_day,
        league_id='00',
        timeout=30,
    )
    data_frames = board.get_data_frames()

    # DataFrame 1: Game details (gameId, gameCode, gameStatusText)
    df_game_details = data_frames[1][['gameId', 'gameCode', 'gameStatusText']].copy()
    df_game_details.rename(columns={'gameStatusText': 'RESULT'}, inplace=True)

    # Extract Away and Home Team Tricodes from gameCode
    # Example gameCode: '20260331/PHXORL' -> away_tricode = 'PHX', home_tricode = 'ORL'
    df_game_details['AWAY_TRICODE'] = df_game_details['gameCode'].apply(lambda x: x.split('/')[1][:3])
    df_game_details['HOME_TRICODE'] = df_game_details['gameCode'].apply(lambda x: x.split('/')[1][3:])

    # DataFrame 2: Team scores (gameId, teamTricode, teamCity, teamName, score)
    df_team_scores = data_frames[2][['gameId', 'teamTricode', 'teamCity', 'teamName', 'score']]

    # Merge to get AWAY team info
    df_away = pd.merge(
        df_game_details,
        df_team_scores,
        left_on=['gameId', 'AWAY_TRICODE'],
        right_on=['gameId', 'teamTricode'],
        how='left'
    )
    df_away.rename(columns={'teamCity': 'AWAY_CITY', 'teamName': 'AWAY_NAME', 'score': 'AWAY_SCORE'},
                inplace=True)

    # Merge to get HOME team info
    df_final = pd.merge(
        df_away,
        df_team_scores,
        left_on=['gameId', 'HOME_TRICODE'],
        right_on=['gameId', 'teamTricode'],
        how='left',
        suffixes=('_away', '_home')
    )
    df_final.rename(columns={'teamCity': 'HOME_CITY', 'teamName': 'HOME_NAME', 'score': 'HOME_SCORE'},
                    inplace=True)

    # Combine city and name for full team name
    df_final['AWAY'] = df_final['AWAY_CITY'] + ' ' + df_final['AWAY_NAME']
    df_final['HOME'] = df_final['HOME_CITY'] + ' ' + df_final['HOME_NAME']

    # Select relevant columns for the base matches_df
    matches_df_base = df_final[['gameId', 'AWAY_TRICODE', 'HOME_TRICODE', 'AWAY', 'AWAY_SCORE', 'HOME', 'HOME_SCORE', 'RESULT']]

    # DataFrame 3: Player leaders (gameId, teamTricode, points, rebounds, assists)
    df_leaders = data_frames[3][['gameId', 'teamTricode', 'points', 'rebounds', 'assists']]

    # Find max points, rebounds, assists for each team in each game
    # For AWAY leaders
    df_away_leaders = df_leaders.groupby(['gameId', 'teamTricode']).agg(
        AL_PTS=('points', 'max'),
        AL_REB=('rebounds', 'max'),
        AL_AST=('assists', 'max')
    ).reset_index()

    # For HOME leaders
    df_home_leaders = df_leaders.groupby(['gameId', 'teamTricode']).agg(
        HL_PTS=('points', 'max'),
        HL_REB=('rebounds', 'max'),
        HL_AST=('assists', 'max')
    ).reset_index()

    # Merge away leaders
    matches_df = pd.merge(
        matches_df_base,
        df_away_leaders,
        left_on=['gameId', 'AWAY_TRICODE'],
        right_on=['gameId', 'teamTricode'],
        how='left'
    )
    matches_df.drop(columns=['teamTricode'], inplace=True) # Drop the redundant teamTricode

    # Merge home leaders
    matches_df = pd.merge(
        matches_df,
        df_home_leaders,
        left_on=['gameId', 'HOME_TRICODE'],
        right_on=['gameId', 'teamTricode'],
        how='left'
    )
    matches_df.drop(columns=['teamTricode', 'AWAY_TRICODE', 'HOME_TRICODE'], inplace=True)

    # Fill NaN values for leaders with 0, as the original scraping used 0 if not found
    matches_df[['AL_PTS', 'AL_REB', 'AL_AST', 'HL_PTS', 'HL_REB', 'HL_AST']] = matches_df[['AL_PTS', 'AL_REB', 'AL_AST', 'HL_PTS', 'HL_REB', 'HL_AST']].fillna(0)


    matches_df['MATCH_RESULT'] = 0

    for i in range(len(matches_df)):
        # Scores from nba_api should be numeric, so direct conversion is fine
        points_diff = abs(int(matches_df.loc[i, 'AWAY_SCORE']) - int(matches_df.loc[i, 'HOME_SCORE']))
        if points_diff < 10 and points_diff > 3:
            matches_df.loc[i, 'MATCH_RESULT'] += 1
        elif points_diff <= 3:
            matches_df.loc[i, 'MATCH_RESULT'] += 2

    for i in range(len(matches_df)):
        if matches_df.loc[i, 'AL_PTS'] > 40 or matches_df.loc[i, 'HL_PTS'] > 40:
            matches_df.loc[i, 'MATCH_RESULT'] += 2
        elif matches_df.loc[i, 'AL_PTS'] > 30 or matches_df.loc[i, 'HL_PTS'] > 30:
            matches_df.loc[i, 'MATCH_RESULT'] += 1

    for i in range(len(matches_df)):
        if matches_df.loc[i, 'AL_REB'] > 20 or matches_df.loc[i, 'HL_REB'] > 20:
            matches_df.loc[i, 'MATCH_RESULT'] += 1
        if matches_df.loc[i, 'AL_AST'] > 15 or matches_df.loc[i, 'HL_AST'] > 15:
            matches_df.loc[i, 'MATCH_RESULT'] += 1

    # Points for OT
    matches_df['MATCH_RESULT'] = matches_df.apply(lambda x: x['MATCH_RESULT'] + 1 if 'OT' in str(x['RESULT']) else x['MATCH_RESULT'], axis=1)

    completed_games = matches_df['RESULT'].astype(str).str.contains(
        'Final', case=False, na=False
    )
    matches_df['BLOWOUT_FLAG'] = calculate_blowout_flags(
        matches_df['AWAY_SCORE'],
        matches_df['HOME_SCORE'],
        completed_games,
    )

    matches_df['NBA_API_BOX_SCORE'] = np.nan
    for index in matches_df.index[completed_games]:
        game_id = str(matches_df.loc[index, 'gameId'])
        print(f'Calculating NBA API box-score rating for game {game_id}...', flush=True)
        box_score_frames = run_with_network_retries(
            f'NBA API box score for game {game_id}',
            lambda game_id=game_id: boxscoretraditionalv3.BoxScoreTraditionalV3(
                game_id=game_id,
                timeout=30,
            ).get_data_frames(),
        )
        if len(box_score_frames) < 3:
            raise ValueError(
                f'NBA API returned incomplete box-score data for game {game_id}.'
            )
        margin = (
            int(matches_df.loc[index, 'AWAY_SCORE'])
            - int(matches_df.loc[index, 'HOME_SCORE'])
        )
        matches_df.loc[index, 'NBA_API_BOX_SCORE'] = calculate_nba_api_box_score(
            box_score_frames[0], box_score_frames[2], margin
        )

    matches_df['NBA_API_EXCITEMENT'] = np.nan
    matches_df['GAMEWINNER_COMPONENT'] = np.nan
    if completed_games.any():
        if not WIN_PROBABILITY_MATRIX_PATH.is_file():
            raise FileNotFoundError(
                'Existing win-probability matrix not found: '
                f'{WIN_PROBABILITY_MATRIX_PATH}. Build it separately before '
                'running the NBA models.'
            )
        probability_model = WinProbabilityMatrix.load(
            WIN_PROBABILITY_MATRIX_PATH
        )
        for index in matches_df.index[completed_games]:
            game_id = matches_df.loc[index, 'gameId']
            print(
                f'Calculating NBA win-probability excitement for game {game_id}...',
                flush=True,
            )
            started_at = time.perf_counter()
            try:
                excitement, gamewinner_component = calculate_nba_game_components(
                    game_id, probability_model
                )
                matches_df.loc[index, 'NBA_API_EXCITEMENT'] = excitement
                matches_df.loc[index, 'GAMEWINNER_COMPONENT'] = (
                    gamewinner_component
                )
                print(
                    f'Finished NBA game {game_id} in '
                    f'{time.perf_counter() - started_at:.1f}s.',
                    flush=True,
                )
            except (requests.RequestException, ValueError, KeyError) as error:
                print(
                    f'Could not calculate excitement/game-winner components '
                    f'for NBA game {game_id}: '
                    f'{error} (after {time.perf_counter() - started_at:.1f}s)',
                    flush=True,
                )

    score_df = matches_df[
        [
            'AWAY',
            'HOME',
            'MATCH_RESULT',
            'NBA_API_BOX_SCORE',
            'NBA_API_EXCITEMENT',
            'GAMEWINNER_COMPONENT',
            'BLOWOUT_FLAG',
        ]
    ]
    return score_df


def classify_game_quality(aggregate_score):
    if pd.isna(aggregate_score):
        return None
    if aggregate_score >= 12:
        return 'Good'
    if aggregate_score >= 10:
        return 'Medium'
    return 'Bad'


def run_all_models(match_date: datetime.date) -> pd.DataFrame:
    """Combine the NBA API scoring rules and win-probability excitement."""
    aggregated = run_with_network_retries(
        'NBA API models', lambda: run_model_nba_api(match_date)
    ).copy()
    if aggregated.empty:
        return aggregated

    aggregated.rename(columns={'MATCH_RESULT': 'NBA_API_SCORE'}, inplace=True)
    aggregated['NBA_API_SCORE'] = pd.to_numeric(
        aggregated['NBA_API_SCORE'], errors='coerce'
    )
    aggregated['NBA_API_BOX_SCORE'] = pd.to_numeric(
        aggregated['NBA_API_BOX_SCORE'], errors='coerce'
    )
    aggregated['NBA_API_EXCITEMENT'] = (
        pd.to_numeric(aggregated['NBA_API_EXCITEMENT'], errors='coerce') / 100
    ).round(2)
    aggregated['GAMEWINNER_COMPONENT'] = pd.to_numeric(
        aggregated['GAMEWINNER_COMPONENT'], errors='coerce'
    )
    score_columns = [
        'NBA_API_SCORE',
        'NBA_API_BOX_SCORE',
        'NBA_API_EXCITEMENT',
        'GAMEWINNER_COMPONENT',
    ]
    aggregated['MODELS_AVAILABLE'] = aggregated[
        ['NBA_API_SCORE', 'NBA_API_BOX_SCORE']
    ].notna().sum(axis=1)
    aggregated['AGGREGATED_RESULT'] = aggregated[score_columns].sum(
        axis=1, min_count=1
    )
    aggregated['GAME_LABEL'] = aggregated.apply(
        lambda row: classify_game_quality(row['AGGREGATED_RESULT']),
        axis=1,
    )
    return aggregated.sort_values('AGGREGATED_RESULT', ascending=False).reset_index(drop=True)


def send_results_email(score_df, recipients, match_date):
    sender = os.environ.get('NBA_GMAIL_ADDRESS')
    app_password = os.environ.get('NBA_GMAIL_APP_PASSWORD')
    if not sender or not app_password:
        raise RuntimeError(
            'Set NBA_GMAIL_ADDRESS and NBA_GMAIL_APP_PASSWORD before using --email.'
        )
    if isinstance(recipients, str):
        recipient_list = [recipients.strip()] if recipients.strip() else []
    else:
        recipient_list = list(
            dict.fromkeys(
                recipient.strip()
                for recipient in recipients
                if recipient and recipient.strip()
            )
        )
    if not recipient_list:
        raise RuntimeError(
            'Add email addresses to the recipients CSV or pass --email-to.'
        )

    report_date = match_date
    message = EmailMessage()
    message['Subject'] = f'NBA model results for {report_date:%Y-%m-%d}'
    message['From'] = sender
    message['To'] = 'undisclosed-recipients:;'
    if score_df is None or score_df.empty:
        report_text = f'No model results were available for {report_date:%Y-%m-%d}.'
        report_html = (
            '<html><body style="font-family:Arial,sans-serif;color:#222;">'
            f'<p>{html.escape(report_text)}</p></body></html>'
        )
    else:
        score_df = score_df.copy()
        if 'GAMEWINNER_COMPONENT' in score_df.columns:
            email_score_components = [
                column
                for column in (
                    'NBA_API_SCORE',
                    'NBA_API_BOX_SCORE',
                    'NBA_API_EXCITEMENT',
                )
                if column in score_df.columns
            ]
            score_df['AGGREGATED_RESULT'] = (
                score_df[email_score_components]
                .apply(pd.to_numeric, errors='coerce')
                .sum(axis=1, min_count=1)
                if email_score_components
                else np.nan
            )
            if 'GAME_LABEL' in score_df.columns:
                score_df['GAME_LABEL'] = score_df['AGGREGATED_RESULT'].apply(
                    classify_game_quality
                )

        score_labels = {
            'NBA_API_SCORE': 'NBA API score',
            'NBA_API_BOX_SCORE': 'NBA API box-score score',
            'NBA_API_EXCITEMENT': 'NBA API excitement score',
            'BLOWOUT_FLAG': 'Blowout (15+ point margin)',
            'MODELS_AVAILABLE': 'Scoring components available',
            'AGGREGATED_RESULT': 'Combined score',
            'GAME_LABEL': 'Game quality',
        }
        label_colors = {
            'Good': ('#d9ead3', '#38761d'),
            'Medium': ('#fff2cc', '#7f6000'),
            'Bad': ('#f4cccc', '#990000'),
        }
        text_cards = []
        html_cards = []

        for index, (_, row) in enumerate(score_df.iterrows(), start=1):
            if 'AWAY' in score_df.columns and 'HOME' in score_df.columns:
                matchup = f"{row['AWAY']} vs {row['HOME']}"
                detail_columns = [
                    column for column in score_df.columns
                    if column not in {'AWAY', 'HOME'}
                ]
            elif 'Teams' in score_df.columns:
                matchup = str(row['Teams'])
                detail_columns = [
                    column for column in score_df.columns if column != 'Teams'
                ]
            else:
                matchup = f'Game {index}'
                detail_columns = list(score_df.columns)
            detail_columns = [
                column
                for column in detail_columns
                if column != 'GAMEWINNER_COMPONENT'
            ]

            game_label = row.get('GAME_LABEL')
            label_text = 'N/A' if pd.isna(game_label) else str(game_label)
            label_background, label_color = label_colors.get(
                label_text, ('#eeeeee', '#555555')
            )
            details = []
            html_details = []
            for column in detail_columns:
                if column == 'GAME_LABEL':
                    continue
                value = row[column]
                if column == 'BLOWOUT_FLAG':
                    value_text = (
                        'N/A' if pd.isna(value) else 'Yes' if value else 'No'
                    )
                else:
                    value_text = 'N/A' if pd.isna(value) else str(value)
                label = score_labels.get(column, column.replace('_', ' ').title())
                details.append(f'  {label}: {value_text}')
                html_details.append(
                    '<tr>'
                    '<td style="padding:5px 8px;color:#555;">'
                    f'{html.escape(label)}</td>'
                    '<td style="padding:5px 8px;text-align:right;font-weight:bold;">'
                    f'{html.escape(value_text)}</td>'
                    '</tr>'
                )

            text_cards.append(
                f'{matchup}\n  Game quality: {label_text}\n'
                + '\n'.join(details)
            )
            html_cards.append(
                '<table role="presentation" width="100%" cellpadding="0" '
                'cellspacing="0" style="margin:0 0 12px;border:2px solid '
                f'{label_color};background:{label_background};'
                'border-radius:6px;border-collapse:separate;">'
                '<tr><td style="padding:10px 12px;background:#f2f5f8;'
                'font-size:16px;font-weight:bold;">'
                f'{html.escape(matchup)}</td>'
                '<td align="right" style="padding:10px 12px;background:'
                f'{label_background};color:{label_color};font-weight:bold;">'
                f'{html.escape(label_text.upper())}</td></tr>'
                f'{"".join(html_details)}'
                '</table>'
            )

        report_text = (
            f'NBA model results for {report_date:%Y-%m-%d}\n\n'
            + '\n\n'.join(text_cards)
        )
        report_html = (
            '<html><body style="margin:0;padding:16px;background:#f6f7f8;'
            'font-family:Arial,sans-serif;color:#222;">'
            '<table role="presentation" width="100%" cellpadding="0" '
            'cellspacing="0"><tr><td align="center">'
            '<table role="presentation" width="100%" cellpadding="0" '
            'cellspacing="0" style="max-width:600px;">'
            '<tr><td style="padding:0 0 12px;font-size:20px;font-weight:bold;">'
            f'NBA model results - {report_date:%Y-%m-%d}</td></tr>'
            f'<tr><td>{"".join(html_cards)}</td></tr>'
            '</table></td></tr></table></body></html>'
        )

    message.set_content(report_text)
    message.add_alternative(report_html, subtype='html')

    for attempt in range(1, MAX_NETWORK_ATTEMPTS + 1):
        try:
            with smtplib.SMTP('smtp.gmail.com', 587, timeout=30) as server:
                server.starttls(context=ssl.create_default_context())
                server.login(sender, app_password)
                server.send_message(message, to_addrs=recipient_list)
            print(
                f'Results email sent to {len(recipient_list)} recipient(s).',
                flush=True,
            )
            return
        except socket.gaierror as error:
            if attempt == MAX_NETWORK_ATTEMPTS:
                raise
            delay = NETWORK_RETRY_DELAY_SECONDS * attempt
            print(
                f'Gmail DNS lookup failed on attempt '
                f'{attempt}/{MAX_NETWORK_ATTEMPTS}: {error}. '
                f'Retrying in {delay}s...',
                flush=True,
            )
            time.sleep(delay)


def parse_match_date(value):
    try:
        match_date = datetime.date.fromisoformat(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError('Date must be in YYYY-MM-DD format.') from error
    if match_date.isoformat() != value:
        raise argparse.ArgumentTypeError('Date must be in YYYY-MM-DD format.')
    return match_date


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        '--all',
        action='store_true',
        help='Compatibility option; the combined NBA API model always runs.',
    )
    parser.add_argument('--email', action='store_true', help='Email the results using Gmail SMTP.')
    parser.add_argument(
        '--date',
        type=parse_match_date,
        default=datetime.date.today() - datetime.timedelta(days=1),
        metavar='YYYY-MM-DD',
        help='Game date to fetch (defaults to yesterday).',
    )
    parser.add_argument(
        '--email-to',
        help='Send to one address instead of the CSV (legacy override).',
    )
    parser.add_argument(
        '--email-csv',
        type=Path,
        default=EMAIL_RECIPIENTS_PATH,
        metavar='PATH',
        help=f'CSV with an email column (defaults to {EMAIL_RECIPIENTS_PATH.name}).',
    )
    args = parser.parse_args()

    score_df = run_all_models(args.date)

    if score_df is not None:
        print(score_df)
        score_df.to_csv(f'nba_model_results_{args.date}.csv', index=False)
    if args.email:
        recipients = (
            [args.email_to]
            if args.email_to
            else load_email_recipients(args.email_csv)
        )
        send_results_email(score_df, recipients, args.date)