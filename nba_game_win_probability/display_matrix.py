"""Create a standalone HTML viewer for a saved NBA win-probability matrix."""

import argparse
import json
from pathlib import Path

from win_probability import WinProbabilityMatrix


def render_matrix_html(model: WinProbabilityMatrix) -> str:
    periods = list(range(1, model.counts.shape[0]))
    time_bins = list(range(model.counts.shape[1] - 1, -1, -1))
    margins = list(range(-model.max_margin, model.max_margin + 1))
    cells = []
    for period in periods:
        for time_bin in time_bins:
            for margin in margins:
                count = int(
                    model.counts[period, time_bin, margin + model.max_margin]
                )
                prediction = model.predict_state(
                    period, time_bin * model.bin_seconds, margin, 0
                )
                if prediction.home_win_probability is not None:
                    cells.append(
                        [
                            period,
                            time_bin,
                            margin,
                            count,
                            prediction.home_win_probability,
                        ]
                    )

    period_options = "\n".join(
        f'<option value="{period}">{period}</option>' for period in periods
    )
    time_headers = "\n".join(
        f"<th>{time_bin * model.bin_seconds // 60:02d}:"
        f"{time_bin * model.bin_seconds % 60:02d}</th>"
        for time_bin in time_bins
    )
    margin_rows = "\n".join(f"<tr><th>{margin:+d}</th>" for margin in margins)
    html_template = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>NBA win probability matrix</title>
<style>
body { font: 14px system-ui, sans-serif; margin: 20px; color: #222; }
.controls { display: flex; flex-wrap: wrap; gap: 18px; align-items: center; }
.summary { color: #555; margin: 12px 0; }
.table-wrap { max-height: 78vh; overflow: auto; border: 1px solid #bbb; }
table { border-collapse: separate; border-spacing: 1px; white-space: nowrap; }
th, td { min-width: 66px; padding: 5px; text-align: center; }
thead th { position: sticky; top: 0; background: #e8edf2; z-index: 2; }
th:first-child { position: sticky; left: 0; background: #e8edf2; z-index: 1; }
thead th:first-child { z-index: 3; }
td { font-variant-numeric: tabular-nums; }
.empty { background: #f2f2f2; color: #999; }
small { display: block; color: #333; font-size: 10px; }
.legend { margin: 8px 0; color: #555; }
</style>
</head>
<body>
<h1>NBA home win probability</h1>
<div class="controls">
  <label>Period: <select id="period">__PERIOD_OPTIONS__</select></label>
  <label>Show:
    <select id="display-mode">
      <option value="probability">Home-win probability</option>
      <option value="count">Games observed (n)</option>
    </select>
  </label>
</div>
<p class="summary">Training games: __TRAINING_GAMES__ · Occupied cells: __OCCUPIED_CELLS__
· Distinct game-state observations across all cells: __STATE_OBSERVATIONS__
· Clock bin: __BIN_SECONDS__ seconds</p>
<p class="legend">Rows are home score − away score. Columns are clock-bin start times,
with time remaining rounded down. Hover a cell for its exact probability and sample count.
All probabilities use the same Gaussian-weighted smoothing. Exact-state game counts are
shown; zero means the state was not directly observed.</p>
<div class="table-wrap">
<table id="matrix">
<thead><tr><th>Home margin</th>__TIME_HEADERS__</tr></thead>
<tbody id="matrix-body"></tbody>
</table>
</div>
<script>
const CELLS = __CELLS__;
const MARGINS = __MARGINS__;
const TIME_BINS = __TIME_BINS__;
const PERIOD_SELECT = document.getElementById("period");
const MODE_SELECT = document.getElementById("display-mode");
const BODY = document.getElementById("matrix-body");
const CELL_MAP = new Map(
  CELLS.filter(cell => cell[0] === Number(PERIOD_SELECT.value))
       .map(cell => [`${cell[2]},${cell[1]}`, cell])
);

function colorForProbability(probability) {
  const low = [211, 76, 76];
  const middle = [248, 248, 248];
  const high = [63, 135, 205];
  const start = probability < 0.5 ? low : middle;
  const end = probability < 0.5 ? middle : high;
  const fraction = probability < 0.5 ? probability * 2 : (probability - 0.5) * 2;
  const rgb = start.map((value, index) =>
    Math.round(value + (end[index] - value) * fraction)
  );
  return `rgb(${rgb.join(",")})`;
}

function render() {
  const period = Number(PERIOD_SELECT.value);
  const mode = MODE_SELECT.value;
  BODY.replaceChildren();
  for (const margin of MARGINS) {
    const row = document.createElement("tr");
    const label = document.createElement("th");
    label.textContent = margin > 0 ? `+${margin}` : String(margin);
    row.appendChild(label);
    for (const timeBin of TIME_BINS) {
      const cell = CELL_MAP.get(`${margin},${timeBin}`);
      const td = document.createElement("td");
      if (!cell) {
        td.className = "empty";
        td.textContent = "—";
        td.title = "No games observed for this exact state";
      } else {
        const [, , , count, probability] = cell;
        td.title = `Home win: ${(probability * 100).toFixed(2)}% · Exact-state games: ${count}`;
        if (mode === "probability") {
          td.textContent = `${(probability * 100).toFixed(1)}%`;
          td.style.backgroundColor = colorForProbability(probability);
        } else {
          td.textContent = count.toLocaleString();
        }
      }
      row.appendChild(td);
    }
    BODY.appendChild(row);
  }
}

function selectPeriod() {
  const period = Number(PERIOD_SELECT.value);
  CELL_MAP.clear();
  for (const cell of CELLS) {
    if (cell[0] === period) CELL_MAP.set(`${cell[2]},${cell[1]}`, cell);
  }
  render();
}

PERIOD_SELECT.addEventListener("change", selectPeriod);
MODE_SELECT.addEventListener("change", render);
render();
</script>
</body>
</html>
"""
    return (
        html_template.replace("__PERIOD_OPTIONS__", period_options)
        .replace("__TRAINING_GAMES__", f"{model.training_games:,}")
        .replace("__OCCUPIED_CELLS__", f"{len(cells):,}")
        .replace("__STATE_OBSERVATIONS__", f"{int(model.counts.sum()):,}")
        .replace("__BIN_SECONDS__", str(model.bin_seconds))
        .replace("__TIME_HEADERS__", time_headers)
        .replace("__CELLS__", json.dumps(cells, separators=(",", ":")))
        .replace("__MARGINS__", json.dumps(margins, separators=(",", ":")))
        .replace("__TIME_BINS__", json.dumps(time_bins, separators=(",", ":")))
        .replace(
            '<tbody id="matrix-body"></tbody>',
            f"<tbody id=\"matrix-body\">{margin_rows}</tbody>",
        )
    )


def main() -> None:
    project_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model",
        type=Path,
        default=project_dir / "win_probability_matrix.npz",
        help="Path to a matrix created by build_matrix.py",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=project_dir / "win_probability_matrix.html",
        help="Path for the standalone HTML viewer",
    )
    args = parser.parse_args()

    model = WinProbabilityMatrix.load(args.model)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(render_matrix_html(model), encoding="utf-8")
    print(f"Saved matrix viewer: {args.output}")
    print(f"Occupied cells: {int((model.counts > 0).sum()):,}")
    print(f"Distinct game-state observations: {int(model.counts.sum()):,}")


if __name__ == "__main__":
    main()
