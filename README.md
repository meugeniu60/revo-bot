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
- Connect matching round ports to pass values between blocks. An unconnected scalar input has an editable value. Connect triangular **Next** ports to the triangular input of the next check. Right-click a wire to remove it. Select a block and press **Delete** to remove the block and its wires.
- Each buy chain is an independent entry opportunity. All buy checks in one chain must pass. Any sell check attached to that chain can close its position. A buy chain without a sell check holds the position indefinitely.
- **File → New Rule…** creates a Python file in `custom_rules/`. Edit its `check(ctx, inputs, settings, outputs)` function, then select **File → Reload Rules**. Return a single Boolean and write declared outputs into the supplied dictionary by name. Sell rules may define scalar settings in their Python definition and expose only execution ports.
- The planner autosaves to `.revo-workspace.json`. A run takes a snapshot of the graph. Changes apply on the next Start. Open positions keep the exit graph and parameter values captured at entry.

## Trading and validation

The paper account starts with **$10,000** and buys **$100 per position**, with at most one position per symbol. The adapter polls USD-quoted crypto pairs every five seconds in the EEA region. Set the `REVO_REGION` environment variable to use another supported Revolut X region. Equity markets require a separate provider. [Revolut X API reference](https://developer.revolut.com/docs/api/revolut-x-crypto-exchange)

Live checks use the last trade price. Paper buys fill at the current ask and sells fill at the bid. Returns use portfolio equity marked at the bid. The funds chart shows uninvested cash. Day, week (Monday start), and month returns use UTC calendar boundaries. Click a position to follow its price from entry. The paper account and its charts are checkpointed in `.revo-paper.sqlite3` on fills, periodically, and when stopping.

**File → Validation Run…** accepts a UTC start date, duration, **1R in USD**, and a **banking plan** (Standard, Plus, Premium, Metal or Ultra). Starting a run immediately opens the separate **Validation** tab, with progress, elapsed time, approximate time remaining, active/closed position counters, fee totals, and a realized P/L chart in R. **Stop validation** works during initialization and replay. Cancelled or failed runs retain partial results without enabling the final calculator. Hide or reopen the tab through **View**.

Validation uses the ordinary crypto exchange fees from [Revolut's Romanian personal fee schedule](https://www.revolut.com/ro-RO/legal/exchangingcryptocurrenciespersonalfees/) and its linked [USD minimum-fee table](https://cdn.revolut.com/terms_and_conditions/pdf/crypto_minimum_fees_local_currency_f3d04376_1.0.0_1766757154_en.pdf), checked on 11 December 2026. A fee is the **greater** of the applicable minimum and the plan's percentage, not their sum. The current schedule is applied throughout the replay, including historical dates; historical fee changes are not modeled.

There is no starting cash balance or capital limit. Every entry spends **1R including its purchase fee**, with at most one active position per symbol. For `fee(value, plan)` in USD:

- Invested amount: `R - fee(R, plan)`.
- Gross sale value: `invested_amount × sell_price / buy_price`.
- Sale proceeds: `gross_sale_value - fee(gross_sale_value, plan)`.
- Realized P/L: `sale_proceeds - R`, expressed in R by dividing by R.

The sale selects its own bracket based on its gross value after the purchase fee. For example, Standard with R = $24 pays $1.49 on entry, leaving $22.51 invested. A 20% price rise produces a $27.012 sale, whose fee is $1.99, giving $1.022 profit. A fall can move the sale to a lower bracket instead. Fee totals are reported separately but are **already deducted** from P/L; no additional fixed-cost multiplication is applied.

Open positions remain open and are marked at the last available replay price, with buy fees deducted and no assumed sale fee. After completion, the calculator starts with the run's R and plan. Changing R recalculates both fees **per recorded position**, rather than scaling the old R total. This requires no new market download: strategy decisions use prices and indicators, not stake size. The chart and counters retain the original run settings.

This is an **ordinary-crypto retail exchange-fee estimate**, not Revolut X execution pricing. Monthly fair-usage charges, stablecoin-specific pricing/exemptions, and retail spreads are excluded and labeled in the UI. The USD table is used directly, with no RON/EUR conversion. Amounts retain calculation precision internally and are rounded for display, so cent-level settlement rounding may differ.

The worker downloads historical candles for currently listed USD pairs and replays completed closes in timestamp order. Strategies using quotes alone use hourly candles for periods up to 31 days, otherwise daily candles; strategies using indicators use the strategy interval. Validation uses the candle close for both sides of each fill. Results exclude slippage and delisted markets absent from the current universe. A rule using the previous price compares consecutive observations, so its sampling period differs between live quotes and candle replay. Full-market candle downloads can still take several minutes or longer. Validation never downloads individual trades or requires valid live quote prices. Price and volume indicators use completed candles; smaller supported candles are aggregated for custom intervals. Missing candles break the affected history. Transaction counts are unavailable (not zero), so dependent built-in checks are skipped. Custom rules should handle unavailable metrics through `MetricUnavailable`. Live trading continues to use trade-based indicators.

## Variables and sampling intervals

Open **Variables** in the planner toolbox. Each block reads data for the symbol currently being evaluated.

| Variable | Output | Sample time and units |
| --- | --- | --- |
| Price | Scalar | Current evaluation price in USD per base unit. Live runs use the last trade price in the quote. Validation uses the execution candle’s close. |
| Price (Series) | Series | Last execution price in each completed interval, in USD per base unit. |
| Transactions | Scalar | Number of executed market trades in the latest completed strategy interval. |
| Transactions (Series) | Series | Trade count in each completed source interval. |
| Volume | Scalar | Total base units traded in the latest completed strategy interval, e.g. BTC for BTC/USD. |
| Volume (Series) | Series | Base units traded in each completed source interval. |

**Indicators (min)** sets the strategy’s default UTC interval (1, 5, 15, 60 or 1440 minutes, initially 5). Each series block has its own **Interval min** setting. Use **0** to follow the strategy or enter **1–1440** whole minutes. For example, a five-minute strategy can compare a two-minute volume series with a fifteen-minute price series. Two instances of the same variable can use different intervals. Changing a source interval changes the duration of a sample and therefore the elapsed time covered by a Fourier window or horizon.

Series contain up to 256 consecutive samples in chronological order. Intervals align to multiples of their duration since the Unix epoch. The engine includes trades at the opening boundary and publishes the interval after it closes and all trade pages have arrived. An observed quiet interval contributes zero volume and transactions. Price carries forward once a close is known. Missing coverage restarts that history. Paper checkpoints retain available history across restarts.

### Connecting blocks

Blue round ports and blue wires carry numeric series. Scalar ports carry individual numbers. The **Harmonics** port uses a purple wire for a tuple of component records. The planner checks the types at both ends of a connection. Under **Math**, use **Series value** to select a sample for a scalar rule or **Harmonic details** to select a component by rank.

For example, wire **Price (Series) → Fourier → Prediction → Series value**, then connect its **Value** to **Price ceiling → Maximum**. Set **Index** to `0` to test whether the current price is at or below the *next* forecast price. Index `-1` uses the last forecast in the horizon. An unconnected series input or an unavailable sample skips the dependent check.

## Derivatives and Fourier analysis

**Derivative** accepts any uniformly sampled numeric tuple. **First**, **Second** and **Third** are the latest backward differences divided by the source period in seconds at each order. They require two, three and four samples respectively. For example, a one-minute volume series of `(120, 180)` base units gives a first derivative of `(180 - 120) / 60 = 1` base unit/s. To get the trading rate *within* the latest interval, divide its volume by its duration instead.

**Fourier** accepts the same series. It fits a straight trend to the trailing window, applies a discrete Fourier transform to the residuals, and retains the requested number of positive-frequency components with the largest amplitudes. Both the latest fit and the forecast combine that trend with the retained waves.

| Setting | Range | Default |
| --- | --- | --- |
| Window | 4–256 samples | 32 |
| Harmonics | 1 through `window // 2` components | 3 |
| Horizon | 1–256 future samples | 1 |

| Output | How to use it |
| --- | --- |
| Approximation | Fitted value at the last observed sample, in the input’s units. A sharp last-sample move can put the observation above or below the fitted curve. |
| Harmonics | One `(amplitude, wavelength, phase)` record per retained component, strongest first. Amplitude uses the input’s units, wavelength is seconds per cycle, and phase is radians. The component is `amplitude * cos(2π * t / wavelength + phase)` with `t = 0` at the first sample in the fitted window. **Harmonic details → Rank** starts at 1. |
| Prediction | A series of exactly **Horizon** future values at the input cadence. Index `0` is one source interval ahead. Index `horizon - 1` is the final forecast. This series can feed another Math block. |

For a worked example, take eight five-minute closes of **100, 101, 102, 103, 104, 105, 106, 115** USD. With **Window 8**, **Harmonics 1** and **Horizon 3**, the fitted price at the observed $115 close is **$111.67**. The retained wave has amplitude **$2.09**, wavelength **2,400 seconds**, and phase **−0.094 radians**. The forecast tuple, rounded to cents, is **(114.08, 115.28, 115.53)** at five, ten and fifteen minutes ahead. The first forecast is above the fitted curve’s endpoint and below the latest observed price.

## Rule context reference

Every buy or sell check receives `check(ctx, inputs, settings, outputs)` for one symbol and evaluation time.

| Field | Type | Meaning |
| --- | --- | --- |
| `ctx.symbol` | `str` | Market pair, e.g. `"BTC/USD"`. |
| `ctx.timestamp` | `float` | Evaluation time in Unix seconds (UTC). Live runs use the quote snapshot time. Validation uses the execution candle’s close time. |
| `ctx.price` | `float` | Current evaluation price in USD per base unit. |
| `ctx.previous` | `float` | Previous processed evaluation price for this symbol. The first observation uses `ctx.price`. |
| `ctx.entry` | `float` | Open position’s entry fill price, or `0.0` for a buy check without a position. |
| `ctx.metrics` | `Metrics` | Snapshot for the strategy’s default interval. Set `"uses_metrics": True` in a plug-in’s `RULE` to request it. Newly generated rules already set this flag. |
| `ctx.intervals` | Mapping from minutes to `Metrics` | Available snapshots for intervals requested by the active strategy’s connected blocks and checks. `ctx.at_interval(minutes)` looks one up. Omit the argument or use `0` for the default interval. |

| Field on a snapshot | Meaning |
| --- | --- |
| `ctx.metrics.end` | Closing timestamp of the latest completed interval in Unix seconds. |
| `ctx.metrics.seconds` | Duration of each sample in seconds. |
| `ctx.metrics.prices` | Up to 256 known interval closes in USD per base unit. |
| `ctx.metrics.volumes` | Up to 256 interval totals in base units. |
| `ctx.metrics.transactions` | Up to 256 interval counts of executed trades. |

An unavailable snapshot has zero timestamps/duration and empty histories. Observed series are tuples with a `.seconds` sample period. Index `[-1]` is the latest value. A plain numeric tuple passed to a snapshot method uses that snapshot’s period. For a computed tuple with its own spacing, wrap it in `Series(values, seconds)` from `revo.indicators`.

| Rule call | Result |
| --- | --- |
| `ctx.metrics.derivative(series, order=1)` | Latest derivative of the supplied tuple at order 1, 2 or 3. |
| `ctx.metrics.derivatives(series)` | Tuple of all three orders with `None` for individual unavailable orders. |
| `ctx.metrics.fourier(series, window=32, harmonics=3, horizon=1)` | Named tuple with `.fitted`, `.harmonics` and `.prediction`. Each harmonic has `.amplitude`, `.wavelength` and `.phase`. |

When a requested derivative or Fourier window needs more history, the scalar derivative or Fourier call raises `MetricUnavailable`. The engine skips that check for the current evaluation. Historical validation starts with fresh histories, uses the strategy’s default interval for execution candles when a connected rule needs market metrics, and advances each requested source only through the evaluation timestamp.

### Custom rule with a series input

Declare `input_types` or `output_types` in the plug-in’s `RULE` dictionary to use `"series"` or `"harmonics"` ports. Undeclared ports are scalar. This buy rule accepts **Price (Series)** from any configured interval and compares the first predicted price with the current quote.

```python
RULE = {
    "key": "forecast_above_quote",
    "name": "Forecast above quote",
    "kind": "Buy",
    "description": "Check the next forecast from the connected price history.",
    "inputs": {"Closes": None},
    "input_types": {"Closes": "series"},
    "outputs": (),
    "settings": {},
}

def check(ctx, inputs, settings, outputs):
    model = ctx.metrics.fourier(inputs["Closes"], window=32, harmonics=3, horizon=3)
    return model.prediction[0] > ctx.price
```

A connected variable requests its own history. A custom series output can return a `Series` to pass on its sample period. A plain tuple on a series output assumes the strategy’s default interval.

### Existing strategies and plug-ins

Saved source-specific derivative blocks and **Fourier price** blocks retain their earlier outputs and settings, including the scalar forecast at the selected horizon. Older plug-ins can still call `ctx.metrics.derivative("volume")` for the within-interval volume rate or `ctx.metrics.fourier()` for the original price-only `(fitted, forecast)` pair using the lowest harmonics. For new rules, pass the tuple explicitly to use the generic calculations.

## Extend and test

| Module | Responsibility |
| --- | --- |
| `revo/indicators.py` | Sampled tuples, derivatives and Fourier transforms |
| `revo/rules.py` | Rule contract, built-in checks, and custom rule loading |
| `revo/graph.py` | Block graph, connection validation, and strategy evaluation |
| `revo/market.py` | Public quotes, historical candles, and rate limiting |
| `revo/engine.py` | Paper accounting, worker lifecycle, cancellation, and queued events |
| `revo/validation.py` | Revolut USD fee brackets, banking plans, per-position P/L calculations, and progress estimates |
| `revo/ledger.py` | Persistent paper account and entry-time exit graphs |
| `revo/ui/` | Planner, portfolio views, console, menus, and dialogs |

Run the regression tests with `py -m unittest discover -s tests -v`. The desktop tests require a working Tk display and use temporary project directories.
