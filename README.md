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

**File → Validation Run…** accepts a UTC start date and a duration. The worker downloads historical candles for currently quoted USD pairs and replays completed closes in timestamp order. Periods of up to 31 days use hourly candles. Longer periods use daily candles. Results appear under **Validation** in the regular Status tab. The **Paper** selector returns to the live account. The public endpoint's rate limit means a full-market run can take several minutes.

Validation uses the candle close for both sides of each simulated fill. Results exclude fees, slippage, and delisted markets absent from the current universe. A rule using the previous price compares consecutive observations, so its sampling period differs between live quotes and candle replay.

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
