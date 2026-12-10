# Revo Studio

A Python desktop workspace for building trading rules, paper trading on Revolut X quotes, and replaying strategies against historical prices. The application uses Python 3.10+ and Tkinter. It requires no API key or third-party Python packages.

## Run

From the project directory on Windows, run:

```powershell
py main.py
```

The planner opens with an editable example strategy. **Start** connects to the public feed, and **Stop** finishes the current run. The console records feed errors, trades, and worker state changes. **View** opens or hides tabs, the toolbox, the console, and the bot control.

## Build a strategy

- Drag a toolbox card onto the grid. Expand its chevron to edit defaults before dropping it. Expand a placed block to edit that instance. Drag a block by its title, drag empty grid space to pan, and use the wheel to zoom.
- Connect round ports to pass numeric values. An unconnected numeric input has an editable value. Connect triangular **Next** ports to the triangular input of the next check. Right-click a wire to remove it. Select a block and press **Delete** to remove the block and its wires.
- Each buy chain is an independent entry opportunity. All buy checks in one chain must pass. Any sell check attached to that chain can close its position. A buy chain without a sell check holds the position indefinitely.
- **File → New Rule…** creates a Python file in `custom_rules/`. Edit its `check(ctx, inputs, settings, outputs)` function, then select **File → Reload Rules**. Return a single Boolean and write numeric outputs into the supplied dictionary by name. Sell rules may define scalar settings in their Python definition and expose only execution ports.
- The planner autosaves to `.revo-workspace.json`. A run takes a snapshot of the graph. Changes apply on the next Start. Open positions keep the exit graph and parameter values captured at entry.

## Trading and validation

The paper account starts with **$10,000** and buys **$100 per position**, with at most one position per symbol. The adapter polls USD-quoted crypto pairs every five seconds in the EEA region. Set the `REVO_REGION` environment variable to use another supported Revolut X region. Equity markets require a separate provider. [Revolut X API reference](https://developer.revolut.com/docs/api/revolut-x-crypto-exchange)

Live checks use the last trade price. Paper buys fill at the current ask and sells fill at the bid. Returns use portfolio equity marked at the bid. The funds chart shows uninvested cash. Day, week (Monday start), and month returns use UTC calendar boundaries. Click a position to follow its price from entry. The paper account and its charts are checkpointed in `.revo-paper.sqlite3` on fills, periodically, and when stopping.

**File → Validation Run…** accepts a UTC start date and a duration. The worker downloads historical candles for currently quoted USD pairs and replays completed closes in timestamp order. For strategies using quotes alone, periods of up to 31 days use hourly candles. Longer periods use daily candles. Results appear under **Validation** in the regular Status tab. The **Paper** selector returns to the live account. The public endpoint's rate limit means a full-market run can take several minutes.

Validation uses the candle close for both sides of each simulated fill. Results exclude fees, slippage, and delisted markets absent from the current universe. A rule using the previous price compares consecutive observations, so its sampling period differs between live quotes and candle replay.

## Market indicators

Choose **Indicators (min)** in the planner to set the strategy's UTC interval (1, 5, 15, 60 or 1440 minutes, default 5). Drag the following blocks from **Math** and wire their numeric outputs into a rule. The first, second and third derivatives use elapsed seconds.

| Block | Outputs |
| --- | --- |
| Price derivatives | Backward differences of the last execution price, in USD/s, USD/s² and USD/s³. |
| Volume derivatives | Base units traded per second, followed by the first and second differences of that rate per second. |
| Transaction derivatives | Executed market trades per second, followed by the first and second differences of that rate per second. |
| Fourier price | **Approximation** reconstructs the most recent close. **Prediction** projects the same fitted trend and harmonics forward. Both outputs are in USD. |

Fourier settings are whole numbers. **Window** selects 4–256 closes (default 32). **Harmonics** selects the lowest frequency bins, from 1 through half the window rounded down (default 3). **Horizon** selects 1–256 intervals ahead (default 1). The model fits a straight line, applies a discrete Fourier transform to the residuals, and evaluates the retained components at the requested time. With the defaults the window covers 160 minutes and the forecast looks ahead five minutes.

Live and validation runs aggregate regional public executions by trade ID into completed intervals. A fully observed quiet interval contributes zero volume and transactions and carries forward the last known close. A coverage gap restarts warm-up. On a cold start, price derivatives need two, three or four known closes, and Fourier needs its full window. Each check waits only for the outputs it consumes. Paper checkpoints retain the rolling history. Validation starts with fresh history and uses the strategy's interval for execution candles when a connected rule uses metrics. Long validation periods can take time to download all trade pages.

### Reading the Fourier fit

Imagine drawing a line through the window of closing prices. The model starts with a straight trend line, then adds sine and cosine waves to follow slower swings around that trend. With a 32-close window, the first harmonic completes one cycle across the window, the second completes two, and the third completes three. Keeping fewer harmonics smooths out more of the short-term variation.

`fitted, forecast = ctx.metrics.fourier(...)` returns two USD prices. **Fitted** (the planner’s **Approximation** port) is the height of that curve at the last completed close, `ctx.metrics.end`. **Forecast** (the **Prediction** port) is the height of the same curve at `ctx.metrics.end + horizon * ctx.metrics.seconds`. Changing only the horizon changes where the forecast is evaluated and leaves the fitted value at the same close.

For example, suppose eight consecutive five-minute closes are **100, 101, 102, 103, 104, 105, 106, 115** USD. Calling `ctx.metrics.fourier(window=8, harmonics=1, horizon=1)` gives these values, rounded to cents.

| At the latest close | Five minutes later |
| --- | --- |
| Observed **$115.00**, fitted **$111.67** | Forecast **$114.08** |

The last close sits **$3.33 above the fitted curve**. Here the curve projects upward from $111.67 to $114.08, while the forecast is still below the observed $115.00. In a rule, compare `forecast > fitted` to ask whether the model projects a rise along its curve. Compare `forecast > ctx.price` to ask whether the projection exceeds the current evaluation price.

## Rule context reference

Every buy or sell check receives a read-only `ctx` for one symbol at one evaluation time.

| Field | Type | Meaning |
| --- | --- | --- |
| `ctx.symbol` | `str` | Market pair, e.g. `"BTC/USD"`. Prices are USD per unit of the base asset. |
| `ctx.timestamp` | `float` | Evaluation time in Unix seconds (UTC). Live runs use the quote snapshot time. Validation uses the candle close time. |
| `ctx.price` | `float` | Latest trade price in the live quote, or the completed execution candle’s close in validation. |
| `ctx.previous` | `float` | Price from the previous processed observation for this symbol. Equals `ctx.price` on its first observation. The time between observations can differ from the indicator interval. |
| `ctx.entry` | `float` | Fill price of the open paper position. Live paper buys fill at the ask and validation buys fill at the candle close. The value is `0.0` when evaluating a buy with no open position. |
| `ctx.metrics` | `Metrics` | Completed-interval data for this symbol at the active strategy’s interval. A live quote can be newer than the latest completed interval. |

### Fields on `ctx.metrics`

The history tuples run from oldest to newest. Use `[-1]` for the latest value after checking that the tuple contains data.

| Field | Type | Meaning |
| --- | --- | --- |
| `ctx.metrics.end` | `int` | End of the latest available completed interval, in Unix seconds (UTC). |
| `ctx.metrics.seconds` | `int` | Duration of one indicator interval in seconds, e.g. `300` for five minutes. |
| `ctx.metrics.prices` | `tuple[float, ...]` | Up to 256 consecutive interval closes in USD. A quiet interval carries forward the last known close. |
| `ctx.metrics.volumes` | `tuple[float, ...]` | Total base-asset quantity traded in each of the last three available intervals, e.g. BTC for BTC/USD. |
| `ctx.metrics.transactions` | `tuple[int, ...]` | Number of executed market trades in each of the last three available intervals. |

When the current completed interval is unavailable, `end` and `seconds` are zero and the tuples are empty. A completed interval can have zero volume and zero trades. Price history starts with the first known close.

### Methods for rules

| Call | Return value |
| --- | --- |
| `ctx.metrics.derivative(series, order=1)` | One derivative. Choose `"price"`, `"volume"` or `"transactions"` and order `1`, `2` or `3`. |
| `ctx.metrics.derivatives(series)` | A three-item tuple in first-, second-, third-order sequence, with `None` for each unavailable order. |
| `ctx.metrics.fourier(window=32, harmonics=3, horizon=1)` | A pair of USD prices, `(fitted, forecast)`. Window and horizon count completed intervals. Harmonics counts the retained frequency bins. |

If `derivative()` or `fourier()` needs more history, it raises `MetricUnavailable`. The rule engine skips that check for the current evaluation. Use `derivatives()` when a rule should handle partial history itself.

Custom buy and sell rules can request the same data. Newly generated rules already set `"uses_metrics": True` in `RULE`. Add that entry when updating an older plug-in, or set it to `False` for a rule that uses quotes alone. For example, a buy rule can require both a positive forecast and increasing trading activity:

```python
def check(ctx, inputs, settings, outputs):
    fitted, forecast = ctx.metrics.fourier(window=32, harmonics=3, horizon=1)
    return forecast > ctx.price and ctx.metrics.derivative("transactions", 2) > 0
```

## Extend and test

| Module | Responsibility |
| --- | --- |
| `revo/rules.py` | Rule contract, built-in checks, and custom rule loading |
| `revo/graph.py` | Block graph, connection validation, and strategy evaluation |
| `revo/market.py` | Public quotes, historical candles, and rate limiting |
| `revo/engine.py` | Paper accounting, worker lifecycle, cancellation, and queued events |
| `revo/ledger.py` | Persistent paper account and entry-time exit graphs |
| `revo/ui/` | Planner, portfolio views, console, menus, and dialogs |

Run the regression tests with `py -m unittest discover -s tests -v`. The desktop tests require a working Tk display and use temporary project directories.
