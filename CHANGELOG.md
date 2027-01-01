# Changelog

## 0.3.0 - 2027-01-02

- Add `trend_breakout` (Donchian channel breakout + EMA(200) trend filter + ATR stop + 3R target + time exit) as the simple default strategy on M15, runnable unchanged on M1 through D1. Public design basis and evidence limits are documented in `docs/strategies.md`.
- Extend exploratory backtests to all seven intervals (adds H4 and D1) across every registered strategy; add bounded channel-length rule variants.
- Make automatic broker-cost estimates require explicit user confirmation (Getting Started checkbox or `confirm-costs`) before holdout validation or approval; re-confirmation is required if MT5 cost values change or estimates are overridden. Saving automatic costs while unconfirmed remains valid for exploratory backtests.
- Load enough per-timeframe live/research warm-up candles for higher intervals, lower the research partition floor so three-year D1 samples can be evaluated, and lower the minimum out-of-sample trade gate from 200 to 30 for single-instrument higher-timeframe feasibility.
- Add an in-dashboard MT5 history download control in Backtesting Lab and expand the beginner getting-started guide for automatic open/close trading.
- Accept any broker company unless `XAU_EXPECTED_COMPANY` is set; make the session-schedule setup guidance clearer in the dashboard and docs.

Verification: 164 offline tests passed; ruff and mypy passed. Real MT5 integration and broker backtests were not rerun for this release because no broker account was signed in.

Known limitations: automatic orders still require a fresh MT5 session export, confirmed costs, an approved one-time holdout validation, verified risk baselines, and explicit account authorization. No strategy is automatically approved for trading.

## 0.2.0 — 2026-10-14

- Run ICT and support/resistance backtests on M1, M5, M15, M30 and H1 by default, with batch comparisons, coverage, entry audits and a portable report bundle.
- Separate realistic $1,000 / 0.25% account runs from independent minimum-lot setup studies; expose setups that exceed the account budget without treating study P&L as account returns.
- Count successful entries toward the default backtest limit of 10 per UTC day; support cooldown after consecutive losses.
- Correct opening-price equity and margin sizing, portfolio headroom, expiry, final-candle finalization and transaction-cost risk accounting.
- Fix ICT swing selection and delayed FVG confirmation; reconstruct historical S/R bounces and require sufficient contiguous candles across intervals.
- Speed up timestamp access, data gap checks, exposure accounting and report rendering.
- Verify release lint, types and offline tests on GitHub before building and self-testing the Windows executable.

Verification: 159 offline tests passed; one demo integration test excluded. Ruff and mypy passed. Full research campaign: 35 runs. See [the investigation report](docs/backtest-review-2026-10-14.md) for measured results and cost assumptions.

Research limitations: most tested results remain negative after costs. The positive ICT M30 setup study is too small and exceeds the requested account risk on 57 of 58 entries. M1 has about 103 days of history and M5 about 513 days; neither has three years. No model is automatically approved for live trading.

## 0.1.0 — 2026-10-13

Initial published Aurum release with Windows launcher packaging.
