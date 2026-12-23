# NBA game win probability

This project builds an empirical lookup table from the play-by-play CSVs in
`archive/` and evaluates a game's home-team win probability as the game
progresses.

The model's exact lookup key is:

- period number;
- remaining clock time rounded down into a configurable bin (10 seconds by
  default);
- home score minus away score.

Each completed, non-tied game contributes at most one observation to each
period/clock-bin/score-margin state it reached. Repeated events in the same
state do not count a game more than once. Probabilities are calculated with
Gaussian-weighted smoothing, using a narrower 2-point score-margin bandwidth
and a 2-bin time bandwidth. A non-tied state at 0:00 in the fourth quarter or
overtime is treated as a completed result and receives a certain probability.
The reported probability is for the **home team**; away probability is
`1 - home probability`.

The saved `counts` array stores the sample size for each cell, and `home_wins`
stores the home wins used in its probability. Each count is a number of
distinct completed games that reached that exact state—not a number of events.
A game can contribute to many different cells, but at most once to any one
cell.

Smoothing uses a two-dimensional Gaussian kernel over observed states in the
same period, with bandwidths of 2 score points and 2 clock bins (20 seconds at
the default 10-second resolution). The exact cell, when observed, participates
in the same weighted average as its neighbors. Smoothing is applied uniformly
regardless of sample count, except for non-tied states at 0:00 in the fourth
quarter or overtime, whose outcomes are certain. `training_games` reports the
exact cell's count.

The CSV reader streams files and uses NumPy for the matrix, so it does not load
the multi-gigabyte archive into memory.

## Build the matrix

From this directory:

```powershell
python build_matrix.py
```

By default, this reads `archive/pbp*.csv` and writes
`win_probability_matrix.npz` with 10-second clock bins. To use a different
clock resolution:

```powershell
python build_matrix.py --bin-seconds 60 --output matrix_60s.npz
```

## Evaluate a game

```powershell
python evaluate_game.py --csv archive/pbp2025.csv --game-id 0022400001
```

The output is a CSV with the probability lookup and the number of training
games in each event's exact state. Save it to a file with `--output
game_probabilities.csv`. A count of zero means the exact state was not
observed; its probability is still computed by the same weighted average of
nearby states.

## Calculate game excitement

`calculate_excitement` measures the total movement in win probability as the
sum of absolute changes between consecutive states. For game ratings,
`calculate_game_excitement` weights later swings more heavily: weights rise
smoothly from 0.75 at the start to 1.5 at the end, averaging 1 over game time.
It adds 0.25 displayed points for every minute in the 25–75% win-probability
band during the final 12 minutes. The sampled state is treated as current until
the next sample. It also adds two displayed points if either team's win
probability stays in the 40–60% band for at least two cumulative minutes during
the final five minutes; merely entering the band does not earn that bonus.

It also awards comeback points to the winning team: one displayed point when
that team was at 20% or less, another at 15% or less, and a third at 10% or
less. The comeback bonus is capped at three points. Both functions return
percentage-point units; the NBA model divides the game score by 100 for its
displayed excitement score. The new closeness bonus therefore contributes 25
internal units per qualifying minute, up to three displayed points over 12
minutes:

```python
from win_probability import calculate_game_excitement

excitement = calculate_game_excitement(game_results)
```

Use a chronologically ordered sequence from one game. The score is unchanged
if home-win probabilities are replaced with away-win probabilities, since they
are complements.

`nba_models.py` uses this metric for completed NBA API games. It loads the
existing `win_probability_matrix.npz` and samples each game at the matrix's
clock-bin interval, reevaluating probability at each sample clock; it does not
rebuild or refit the matrix.

## Download and evaluate a game from the NBA API

Install this project's dependencies once:

```powershell
python -m pip install -r requirements.txt
```

Then fetch one NBA Stats game and evaluate every play-by-play event:

```powershell
python run_nba_api_game.py --game-id 0022400001
```

This writes `game_0022400001_win_probabilities.csv` in the project directory.
Choose a different output location or model with `--output` and `--model`.
The script uses NBA Stats' PlayByPlayV3 endpoint; the game ID is the NBA Stats
10-digit ID. Internet access to stats.nba.com is required.

## Display the matrix

Create a standalone HTML viewer with a period selector and a toggle between
probabilities and sample counts:

```powershell
python display_matrix.py
```

Open `win_probability_matrix.html` in a browser. Cells show a probability or
count, and hovering gives both the smoothed probability and the exact-state
count.

To create a PNG heatmap for a particular period, with probabilities and exact
per-cell game counts side by side:

```powershell
python plot_matrix.py --period 4
```

This writes `win_probability_period_4.png`. Matplotlib is required for the PNG
heatmap; the HTML viewer uses only the Python standard library.

## Tests

```powershell
python -m unittest discover -s tests
```
