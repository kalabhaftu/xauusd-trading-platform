# Getting started

You need a Windows PC, the MetaTrader 5 desktop app installed, and a broker account. Aurum asks the official MT5
connector to find and start the usual MT5 installation during its connection check; you do not need to enter a terminal
folder path. If Windows asks to open MT5, keep security protection on and verify the publisher is MetaQuotes Ltd.

## 1. Open the app and connect your account

1. Double-click **AurumLauncher.exe**. Your browser opens the dashboard automatically. A new installation opens
   **Getting Started**; choose it from the left menu later to edit your saved setup.
2. Choose **Demo** or **Live**, enter the account number and exact server shown in MT5, and enter your gold symbol
   (for example `XAUUSD` or `XAUUSDm`). Start with **Demo**.
3. Leave the primary strategy on **trend_breakout** (the simple default), or choose another strategy. Keep
   **Auto execute** selected for the account type. Live accounts show a real-money warning and ask for an extra
   confirmation. Save with **Save setup and check MT5 connection**.
4. A successful check only reads account and market information; it never places an order. Your password stays in
   MT5. If the check fails, keep MT5 logged in and open its **Algo Trading** button, then try again.
5. If you add Telegram bot details, Aurum turns updates on and sends one test message; open the bot and press
   **Start** first so Telegram lets it message you.

## 2. Confirm costs (recommended)

Automatic cost estimates are selected by default. They are good enough for exploratory backtests, but holdout
validation and automatic orders need costs marked as verified.

- Open **More risk and cost settings** on Getting Started, read the automatic estimate, and tick
  **"I checked my broker's spread, commission, and swap and accept these automatic estimates"**, then save again.
- If you know your broker's exact fees, switch that section to **Enter my broker's values** and type them in.
- Un-ticking the automatic-cost checkbox and saving again removes the confirmation; it is required again before
  holdout validation or automatic-order approval.
- MT5's Python API does not expose the account commission schedule, so automatic mode assumes zero commission unless
  you accept that estimate explicitly. The MT5 connection check must exist first; the dashboard creates it when you
  save, and a developer can use `python -m app.main doctor` then `python -m app.main confirm-costs`.

## 3. Download history and run a backtest

1. Open **Backtesting Lab**, expand **Download broker history from MT5** (it is open before any history exists), choose
   intervals and years, and press **Download / refresh history from MT5**. Keep the trading monitor stopped while
   downloading. **M15** and **H1** are a good start; all intervals from **M1 through D1** are supported. Daily (D1)
   validation needs more calendar years of broker history because each candle is one trading day.
2. Choose **Backtest all strategies across all intervals** (or pick one strategy and one interval) and press
   **Start historical analysis**. This simulates trades on downloaded prices and never sends orders to your account.
   Refresh later to see the saved comparison and downloadable reports.

## 4. Validate the strategy you want to automate

1. Choose **Evaluate selected strategy**, select `trend_breakout`, pick the timeframe you want to trade (M15 is the
   default), and tick **Run the explicit one-time final holdout evaluation**.
2. The final 20% of history is claimed once and cannot be retuned afterwards. A strategy only passes when the saved
   checks pass: enough trades (at least 30 combined validation+holdout), profit factor above 1.3, drawdown below 10%,
   positive forward folds, positive stressed costs, acceptable win concentration, and confirmed costs/gap coverage.
3. If it does not pass, the app reports **NO STRATEGY APPROVED FOR AUTOMATION**. That is a valid result; an
   exploratory backtest is never approval. See [research assumptions](research.md) for the exact rules.

## 5. Start monitoring and automatic trading

1. On **Overview**, press **Start strategy monitor** to watch live completed candles. Opening the dashboard alone does
   not start monitoring. The monitor checks every selected strategy on the **Strategies** page.
2. In **SIGNAL_ONLY** mode you receive signals and simulated outcomes without broker orders. For unattended automatic
   open **and** close, keep **Auto execute** selected and complete these one-time steps:
   - Export broker trading sessions. In MT5, compile and run `scripts/ExportSessions.mq5` from the project's
     `scripts` folder in MetaEditor, or attach the read-only `scripts/SessionExporterEA.mq5` helper to an XAUUSD
     chart. Set the helper's `ExportSymbol` input to the exact broker symbol name (for example `XAUUSDm`). Copy
     `xau_sessions.json` (from MT5's `MQL5/Files` folder) to this PC and enter its full path in **Getting Started →
     Broker trading-session schedule file**. The attached helper refreshes the file automatically; missing, stale,
     or wrong-symbol/server exports block entries.
   - Keep the MT5 terminal logged in, **Algo Trading** on, and Python API access allowed.
   - Stop the monitor, then on **Overview** tick the authorization checkbox and press **Authorize Auto execute**
     (or run `python -m app.main arm-demo --confirm-account LOGIN --confirm-first-order` for demo,
     `arm-live ... --confirm-first-live-order` for live). Authorization itself places no order.
   - Start the monitor again. Approved signals can then open orders with broker-side stop-loss and take-profit
     attached, and the monitor closes bot-owned positions at their time exit or if a protective stop is missing.
3. To stop new entries, use **Stop service gracefully** or **halt**. Protective broker stops and targets remain
   active. Automatic orders also stop on daily/weekly loss limits, drawdown, consecutive losses, stale quotes,
   excessive spread, or missing account/session/broker checks.

The separate **Check MT5 connection** launcher action is for after you save an account in Getting Started. If no
account is saved yet, Aurum opens the setup page and explains what to enter; it does not treat missing setup as a
broker connection failure.

**Auto execute** is the default preference; it does not mean orders are already enabled. Risk percentages and the
number of simultaneous positions are adjustable in Getting Started. The app allows risk limits up to 100% instead
of forcing the old 0.5% ceiling; a stop can still fill worse than planned during a fast market or price gap. Live
accounts use real money and can lose real money. If your account currency is not USD, order sizing is intentionally
blocked until support for that currency is added.
