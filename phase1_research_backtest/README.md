# Phase 1 — Research and Backtesting

This project implements the first two weeks of the QuantLab learning plan:

- Load and validate daily OHLCV stock data.
- Sort dates, set a `DatetimeIndex`, and filter an inclusive date range.
- Calculate daily and cumulative close-to-close returns.
- Compare multiple stocks on aligned trading dates.
- Export summary/comparison CSV files and a price/return chart.

Chinese study notes: [WEEK_01_02_SUMMARY.md](WEEK_01_02_SUMMARY.md).
Week 3 indicators and performance metrics: [WEEK_03_SUMMARY.md](WEEK_03_SUMMARY.md).
Week 4–5 cash-account backtesting engine: [WEEK_04_05_SUMMARY.md](WEEK_04_05_SUMMARY.md).
Week 6 baseline strategy comparison: [WEEK_06_SUMMARY.md](WEEK_06_SUMMARY.md).
Week 7 parameter selection and out-of-sample validation: [WEEK_07_SUMMARY.md](WEEK_07_SUMMARY.md).

The provided course data is under `课程资料/DeltaTrader-master/deltatrader/data/price`.
The command detects that folder automatically when QuantLab is located next to
the `课程资料` directory. Otherwise, pass `--data-dir` explicitly.

## Setup

Run these commands from this directory:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Dependencies are listed in `requirements.txt`. The virtual environment is
created without installing packages; run the install commands yourself when
ready. Install the project in editable mode to make its `quantlab` command
available:

```powershell
python -m pip install -r requirements.txt
python -m pip install -e . --no-deps
```

You can also run `python main.py ...` from this directory without installing the
project. During development, individual modules remain available through
`PYTHONPATH=src`.

## Unified project command

The Week 8 entry point routes the learning exercises through one command:

```powershell
quantlab --help
quantlab analyze --help
quantlab backtest --help
quantlab compare --help
quantlab validate --help
```

For example:

```powershell
quantlab analyze --symbols 000001.XSHE 000002.XSHE 000004.XSHE
quantlab backtest --symbol 000001.XSHE
quantlab compare --symbol 000001.XSHE
quantlab validate --symbol 000001.XSHE
```

Equivalent direct invocation, useful before editable installation:

```powershell
python main.py analyze --symbols 000001.XSHE 000002.XSHE 000004.XSHE
python main.py validate --symbol 000001.XSHE
```

Each command accepts the options documented by its corresponding week module.
Output folders default to `outputs/` or a week-specific subfolder under it.
See [WEEK_08_SUMMARY.md](WEEK_08_SUMMARY.md) for the project layout, workflow,
validation checklist, and known limitations.

## Individual weekly exercises

To keep earlier lessons accessible, the modules can also be run directly with
`PYTHONPATH=src`:

```powershell
$env:PYTHONPATH = "src"
python -m quantlab.analysis
```

## Run the exercise

From this directory, the default command analyzes three sample stocks and saves
the results under `outputs/`:

```powershell
$env:PYTHONPATH = "src"
python -m quantlab.analysis
```

Week 3 technical-indicator and moving-average simulation demo:

```powershell
$env:PYTHONPATH = "src"
python -m quantlab.week3_demo
```

This writes `outputs/week3_indicator_backtest.csv` and
`outputs/week3_metrics.csv`. It uses a long-only 20/50-day SMA crossover,
executes at the next available close, and defaults to illustrative 0.1% costs
per side. Override the windows, costs, or symbol with CLI options; these
assumptions are for learning and are not a live-trading model.

Week 4–5 cash-account backtest with next-session-open execution:

```powershell
$env:PYTHONPATH = "src"
python -m quantlab.week4_5_demo
```

It writes daily account ledger, order attempts, completed trades, and metrics
to `outputs/week4_5_*.csv`. See
[WEEK_04_05_SUMMARY.md](WEEK_04_05_SUMMARY.md) for sizing, cost assumptions,
execution rules, limitations, and CLI examples.

Week 6 compares buy-and-hold, 20/50-day SMA crossover, and MACD crossover
strategies with the same account, execution, and cost rules:

```powershell
$env:PYTHONPATH = "src"
python -m quantlab.week6_demo
```

The unified comparison report and per-strategy daily/order/trade details are
written under `outputs/week6/`. See
[WEEK_06_SUMMARY.md](WEEK_06_SUMMARY.md) for metric definitions and exercises.

Week 7 performs chronological training/holdout validation, a training-only SMA
parameter grid, transaction-cost sensitivity, and rolling walk-forward tests:

```powershell
$env:PYTHONPATH = "src"
python -m quantlab.week7_demo
```

Reports are written under `outputs/week7/`. Parameter selection uses only the
training data; see [WEEK_07_SUMMARY.md](WEEK_07_SUMMARY.md) for interpretation,
CLI options, limitations, and leakage/bias exercises.

To select 3–5 stocks and a date range:

```powershell
$env:PYTHONPATH = "src"
python -m quantlab.analysis `
  --symbols 000001.XSHE 000002.XSHE 000004.XSHE `
  --start-date 2020-01-01 `
  --end-date 2021-12-31 `
  --output-dir outputs
```

If the course data is elsewhere:

```powershell
$env:PYTHONPATH = "src"
python -m quantlab.analysis `
  --data-dir "C:\path\to\deltatrader\data\price" `
  --symbols 000001.XSHE 000002.XSHE 000004.XSHE
```

Outputs:

- `outputs/stock_summary.csv`: per-symbol date range, price extremes, daily
  return extremes, and total return.
- `outputs/stock_comparison.csv`: date-aligned closing prices, daily returns,
  and cumulative returns.
- `outputs/price_and_returns.png`: closing-price and cumulative-return charts.

## Learning exercises

1. Open `src/quantlab/data_loader.py`. Explain how the CSV columns become
   numeric data and why the rows are sorted by date.
2. Load one stock and inspect `head()`, `tail()`, `info()`, and `describe()`.
3. Check how many rows are removed by choosing a shorter date range.
4. Explain why the first daily return is empty, while cumulative return starts
   at zero.
5. Compare three, then five symbols. Find the strongest and weakest total
   returns from `stock_summary.csv`.
6. Look at dates missing from one symbol in `stock_comparison.csv`. Explain why
   an outer date alignment is useful.
7. Change the chart labels or add a volume plot, then rerun the analysis.
8. Deliberately create a duplicate date or invalid OHLC value in a temporary
   CSV. Confirm that the loader reports the problem instead of hiding it.

Daily return is computed from closing prices as `close[t] / close[t-1] - 1`.
Cumulative return is measured from the first close in the selected range. Return
values are fractions (`0.1` means `10%`). This is descriptive only; it does not
include fees, slippage, dividends, or execution timing and is not a strategy
backtest.

## Tests

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```
