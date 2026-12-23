# NBA game scoring

[`nba_models.py`](./nba_models.py) now uses NBA Stats API as its only live
basketball data source. The NBA API scoreboard, traditional box score, and
play-by-play feed supply the game data. There are no Basketball-Reference or
Inpredictable requests in the scoring workflow.

## Score components

The combined result keeps the former NBA API scoring rules and applies the
former Basketball-Reference box-score rules to NBA API statistics.

### `NBA_API_SCORE`

The model starts each game at 0 and adds:

| Game feature | Points |
|---|---:|
| Final score margin is 4–9 points | +1 |
| Final score margin is 0–3 points | +2 |
| Either team's leading scorer scores more than 30 points | +1 |
| Either team's leading scorer scores more than 40 points | +2 instead of +1 |
| Either team's leading scorer scores more than 50 points | +2 (same as more than 40) |
| Either team's leading rebounder has more than 20 rebounds | +1 |
| Either team's leading assist-maker has more than 15 assists | +1 |
| The result text contains `OT` | +1 |

These are cumulative categories. Within the scoring, rebounding, and assist
categories, the points are awarded once if either team reaches the threshold.
The strict thresholds mean 30 points, 20 rebounds, or 15 assists do not qualify.

### `NBA_API_BOX_SCORE`

This component preserves the previous box-score scoring rules, but calculates
them exclusively from the NBA API `BoxScoreTraditionalV3` response:

| Box-score feature | Points |
|---|---:|
| Final score margin is less than 4 points | +1 |
| Either player's Game Score (`GmSc`) is at least 28.2 | +2 |
| Either team's `FTA/FGA` ratio is greater than 0.3152173913 | −1 |
| Combined teams' 3-point attempts / field-goal attempts is greater than 0.4827586207 | −1 |

`GmSc` is calculated from NBA API player box-score fields using the
Basketball-Reference formula:

```text
PTS + 0.4*FGM - 0.7*FGA - 0.4*(FTA-FTM)
+ 0.7*OREB + 0.3*DREB + STL + 0.7*AST + 0.7*BLK - 0.4*PF - TOV
```

The table's rules are cumulative. The box-score component can range from −2 to
+3. The source of its statistics is the NBA API; Basketball-Reference is no
longer queried.

### `NBA_API_EXCITEMENT`

For completed games, the model downloads NBA API play-by-play, estimates
home-team win probability at 10-second clock intervals, and scores probability
swings. Later swings receive more weight. The score adds 2 points only if either
team's probability remains in the 40–60% band for at least two cumulative
minutes during the final five minutes; briefly entering the band does not earn
a bonus. Before aggregation, the value is divided by 100 and rounded to two
decimals. The game-winner bonus is reported separately and is not included in
this component.

The win-probability matrix is a local, prebuilt model artifact and is not
retrained during scoring. It was built from the repository's archived
play-by-play CSVs; this repository does not document their original provider.
Game data used to score each requested date is fetched from the NBA API.

### `GAMEWINNER_COMPONENT`

For completed games, this component adds 4 points when a play in the final 10
seconds of the game's last period (including overtime) takes the eventual
winner from a tie or deficit into the lead, and that team stays ahead through
the end of the game. It is 0 when no such play occurs. The component is
reported separately and added to `AGGREGATED_RESULT`; if the play-by-play
timeline cannot be calculated, it is missing. To avoid spoilers, the component
is omitted from the email breakdown, and the emailed combined score and label
are calculated without it. The saved results still include the component and
its contribution to `AGGREGATED_RESULT`.

### Email blowout flag

The email includes `Blowout (15+ point margin)`, set to `Yes` when the final
score difference is 15 points or greater and `No` otherwise. It is `N/A` for
games that are not final or do not have a final score. This flag is
informational and does not add points to the combined score.

## Combined result

`AGGREGATED_RESULT` is the sum of the available scoring components:

```text
NBA_API_SCORE + NBA_API_BOX_SCORE + NBA_API_EXCITEMENT + GAMEWINNER_COMPONENT
```

Missing components are ignored. `MODELS_AVAILABLE` counts the two game-score
components, not data providers. `GAME_LABEL` is based on
`AGGREGATED_RESULT` using these thresholds:

| Aggregate score | Label |
|---|---|
| 12 or higher | Good |
| 10 or higher, but below 12 | Medium |
| Below 10 | Bad |

The combined score is a ranking heuristic, not a calibrated probability.

## Running

Run the combined NBA API model for a date (defaults to yesterday):

```powershell
python nba_models.py --date 2026-11-07
```

The legacy `--all` flag is still accepted for compatibility; the combined
NBA API model runs with or without it. To email the resulting report, add
recipients to `nba_email_recipients.csv` (one address per row under the
`email` header) and run with `--email`:

```csv
email
first@example.com
second@example.com
```

By default, the script reads this CSV next to `nba_models.py`. Use
`--email-csv PATH` to select another CSV. Recipients are sent as undisclosed
recipients. The former `--email-to ADDRESS` option remains available as a
single-recipient override.
