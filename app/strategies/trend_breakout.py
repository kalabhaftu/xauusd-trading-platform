from typing import cast

import numpy as np
import pandas as pd

from app.domain import Direction, Signal
from app.indicators.core import atr, ema
from app.strategies.base import DonchianTrendParameters, Strategy


class DonchianTrendBreakout(Strategy):
    """Classic time-series trend breakout: Donchian channel + EMA filter + ATR bracket.

    Public references behind the simple rule family:
    - Donchian channel breakout and the "Turtle" rules (Curtis Faith, *Way of the Turtle*;
      the original Turtle system used a 20-day channel entry and ATR-based stop).
    - Time-series momentum evidence, e.g. Moskowitz, Ooi & Pedersen (2012),
      "Time Series Momentum", Journal of Financial Economics.
    - Open-source trend/breakout templates in QuantConnect LEAN, backtrader and
      Freqtrade use the same structure: price breaks a prior extreme in the direction
      of a slower trend filter, risk is set from volatility, and winners are allowed
      to run to a fixed multiple of risk.

    The implementation is deliberately causal and free of fitted magic numbers:
    1. Trend regime: EMA(200) of closes. Longs only above it, shorts only below it.
    2. Entry: a completed candle closes above the previous N-bar high (default 20)
       while the prior close was at or below that channel, or below the previous
       N-bar low while the prior close was at or above it. This fires once per
       breakout instead of re-signalling every bar of an extended move.
    3. Stop: entry close minus/plus ATR(14) * 2.0.
    4. Target: 3.0 times the risk distance, plus a time exit (72 hours by default)
       so a stalled trend frees the single position slot.

    Every timeframe from M1 through D1 is supported; only the completed candles of
    the selected interval are inspected. Signals are emitted at the candle close,
    and the live engine still checks the next quote, spread, session, and risk.
    This is a trend-following edge hypothesis, not a promise of profit.
    """

    name = "trend_breakout"
    description = (
        "Trend-following Donchian breakout on any timeframe (default M15): enter when a completed "
        "candle closes beyond the prior 20-bar high/low and on the EMA(200) trend side; "
        "stop is 2 ATR(14), target is 3x risk, with a 72-hour time exit."
    )
    parameters_model = DonchianTrendParameters
    rules_version = 1

    def warmup_bars(self) -> int:
        p = cast(DonchianTrendParameters, self.parameters)
        return max(p.trend_ema_bars, p.channel_bars, p.atr_bars) + 5

    def signals(self, frames: dict[str, pd.DataFrame], symbol: str) -> list[Signal]:
        p = cast(DonchianTrendParameters, self.parameters)
        timeframe = p.entry_timeframe
        frame = frames.get(timeframe)
        required = max(p.trend_ema_bars, p.channel_bars, p.atr_bars) + 1
        if frame is None or len(frame) <= required:
            return []

        close = frame.close.astype(float)
        high = frame.high.astype(float)
        low = frame.low.astype(float)
        trend = ema(close, p.trend_ema_bars).to_numpy(dtype=float)
        average_range = atr(frame, p.atr_bars).to_numpy(dtype=float)
        # Shifted by one bar so the channel contains only completed prior candles.
        upper = high.rolling(p.channel_bars, min_periods=p.channel_bars).max().shift(1).to_numpy(dtype=float)
        lower = low.rolling(p.channel_bars, min_periods=p.channel_bars).min().shift(1).to_numpy(dtype=float)
        closes = close.to_numpy(dtype=float)

        output: list[Signal] = []
        for i in range(max(required, p.trend_ema_bars, p.channel_bars), len(frame)):
            if not np.isfinite([trend[i], average_range[i], upper[i], upper[i - 1],
                                lower[i], lower[i - 1]]).all() or average_range[i] <= 0:
                continue
            long_break = (closes[i - 1] <= upper[i - 1] and closes[i] > upper[i]
                          and closes[i] > trend[i])
            short_break = (closes[i - 1] >= lower[i - 1] and closes[i] < lower[i]
                           and closes[i] < trend[i])
            if long_break == short_break:
                continue
            if long_break:
                direction = Direction.LONG
                stop = closes[i] - average_range[i] * p.atr_stop_multiple
                risk = closes[i] - stop
                target = closes[i] + risk * p.reward_multiple
            else:
                direction = Direction.SHORT
                stop = closes[i] + average_range[i] * p.atr_stop_multiple
                risk = stop - closes[i]
                target = closes[i] - risk * p.reward_multiple
            if stop <= 0 or target <= 0:
                continue
            rationale = (
                "Completed candle closed beyond the prior Donchian channel in the EMA trend direction; "
                "stop is ATR-based and target is a fixed multiple of risk."
            )
            signal = self.make_structural_signal(
                frame, i, symbol, direction, float(stop), float(target),
                p.reward_multiple * 0.999, rationale, "Donchian trend breakout",
                {"atr": float(average_range[i]), "trend_ema": float(trend[i]),
                 "channel_high": float(upper[i]), "channel_low": float(lower[i]),
                 "reward_risk": float(p.reward_multiple), "channel_bars": float(p.channel_bars)},
            )
            if signal is not None:
                output.append(signal)
        return output
