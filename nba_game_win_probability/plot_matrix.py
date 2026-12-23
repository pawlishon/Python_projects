"""Plot a period's win probabilities and exact game counts as heatmaps."""

import argparse
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import LogNorm

from win_probability import WinProbabilityMatrix


def plot_period(
    model: WinProbabilityMatrix, period: int, output_path: str | Path
) -> None:
    if period < 1 or period >= model.counts.shape[0]:
        raise ValueError(f"Period must be between 1 and {model.counts.shape[0] - 1}")

    period_counts = model.counts[period]
    occupied_margins = np.flatnonzero(np.any(period_counts > 0, axis=0))
    occupied_time_bins = np.flatnonzero(np.any(period_counts > 0, axis=1))
    if occupied_margins.size == 0:
        raise ValueError(f"No historical observations for period {period}")

    margin_start, margin_end = int(occupied_margins[0]), int(occupied_margins[-1]) + 1
    time_start, time_end = int(occupied_time_bins[0]), int(occupied_time_bins[-1]) + 1
    counts = period_counts[time_start:time_end, margin_start:margin_end].T[:, ::-1]
    probabilities = np.zeros(counts.shape, dtype=np.float64)
    for row_index, margin_index in enumerate(range(margin_start, margin_end)):
        margin = margin_index - model.max_margin
        for column_index, time_bin in enumerate(range(time_end - 1, time_start - 1, -1)):
            prediction = model.predict_state(
                period, time_bin * model.bin_seconds, margin, 0
            )
            if prediction.home_win_probability is not None:
                probabilities[row_index, column_index] = (
                    prediction.home_win_probability
                )
    count_values = np.ma.masked_where(counts == 0, counts)

    margin_values = np.arange(margin_start, margin_end) - model.max_margin
    time_bins = np.arange(time_start, time_end)[::-1]
    figure_height = max(8, min(24, len(margin_values) * 0.16))
    figure, (probability_axis, count_axis) = plt.subplots(
        ncols=2,
        figsize=(17, figure_height),
        sharey=True,
        constrained_layout=True,
    )

    probability_plot = probability_axis.imshow(
        probabilities,
        origin="lower",
        aspect="auto",
        interpolation="nearest",
        cmap="RdYlBu",
        vmin=0,
        vmax=1,
    )
    probability_axis.set_title("Home-win probability")
    figure.colorbar(probability_plot, ax=probability_axis, label="Probability")

    max_count = max(2, int(counts.max()))
    count_plot = count_axis.imshow(
        count_values,
        origin="lower",
        aspect="auto",
        interpolation="nearest",
        cmap="viridis",
        norm=LogNorm(vmin=1, vmax=max_count),
    )
    count_axis.set_title("Games observed in exact state")
    figure.colorbar(count_plot, ax=count_axis, label="Games (log scale)")
    for row_index, column_index in zip(*np.nonzero(counts)):
        count_axis.text(
            column_index,
            row_index,
            f"{int(counts[row_index, column_index]):,}",
            ha="center",
            va="center",
            fontsize=5,
            color="white" if counts[row_index, column_index] < max_count / 3 else "black",
        )
    tick_step = max(1, len(margin_values) // 30)
    y_ticks = np.arange(0, len(margin_values), tick_step)
    probability_axis.set_yticks(y_ticks, labels=[f"{margin_values[i]:+d}" for i in y_ticks])
    probability_axis.set_ylabel("Home score − away score")

    x_tick_step = max(1, len(time_bins) // 12)
    x_ticks = np.arange(0, len(time_bins), x_tick_step)
    x_labels = [
        f"{time_bins[index] * model.bin_seconds // 60:02d}:"
        f"{time_bins[index] * model.bin_seconds % 60:02d}"
        for index in x_ticks
    ]
    for axis in (probability_axis, count_axis):
        axis.set_xticks(x_ticks, labels=x_labels, rotation=45, ha="right")
        axis.set_xlabel("Clock-bin start (time remaining)")

    figure.suptitle(
        f"Period {period} · {model.training_games:,} completed training games "
        f"· Gaussian smoothing · clock bins: {model.bin_seconds}s"
    )
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output, dpi=180)
    plt.close(figure)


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
        "--period",
        type=int,
        default=4,
        help="Period to plot (default: 4)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="PNG path (default: win_probability_period_<period>.png)",
    )
    args = parser.parse_args()

    model = WinProbabilityMatrix.load(args.model)
    output = args.output or project_dir / f"win_probability_period_{args.period}.png"
    plot_period(model, args.period, output)
    print(f"Saved heatmap: {output}")


if __name__ == "__main__":
    main()
