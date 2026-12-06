# -*- coding: utf-8 -*-
"""
技术指标计算：纯 Python 实现，不依赖 numpy / pandas（便于打包成体积较小的 exe）。

所有函数接收「按时间升序」的序列，返回与输入等长的序列；
数据不足的前段用 None 填充，方便对齐到 K 线。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from market import Kline


def sma(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if period <= 0:
        return out
    running = 0.0
    for i, v in enumerate(values):
        running += v
        if i >= period:
            running -= values[i - period]
        if i >= period - 1:
            out[i] = running / period
    return out


def ema(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    k = 2.0 / (period + 1)
    # 用前 period 个值的 SMA 作为种子
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    prev = seed
    for i in range(period, len(values)):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def rsi(values: list[float], period: int = 14) -> list[float | None]:
    """Wilder 平滑的 RSI。"""
    out: list[float | None] = [None] * len(values)
    if len(values) <= period:
        return out

    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        diff = values[i] - values[i - 1]
        if diff >= 0:
            gains += diff
        else:
            losses -= diff
    avg_gain = gains / period
    avg_loss = losses / period

    def _rsi(g: float, l: float) -> float:
        if l == 0:
            return 100.0
        rs = g / l
        return 100.0 - 100.0 / (1.0 + rs)

    out[period] = _rsi(avg_gain, avg_loss)

    for i in range(period + 1, len(values)):
        diff = values[i] - values[i - 1]
        gain = diff if diff > 0 else 0.0
        loss = -diff if diff < 0 else 0.0
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        out[i] = _rsi(avg_gain, avg_loss)
    return out


def macd(
    values: list[float],
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    """返回 (DIF, DEA, HIST)。HIST = DIF - DEA。"""
    n = len(values)
    ema_fast = ema(values, fast)
    ema_slow = ema(values, slow)

    dif: list[float | None] = [None] * n
    for i in range(n):
        if ema_fast[i] is not None and ema_slow[i] is not None:
            dif[i] = ema_fast[i] - ema_slow[i]

    # DEA 是对 DIF 的 EMA，需要先取出连续非空段
    start = next((i for i, v in enumerate(dif) if v is not None), None)
    dea: list[float | None] = [None] * n
    hist: list[float | None] = [None] * n
    if start is None:
        return dif, dea, hist

    seg = [v for v in dif[start:] if v is not None]
    if len(seg) < signal:
        return dif, dea, hist
    dea_seg = ema(seg, signal)
    for offset, val in enumerate(dea_seg):
        idx = start + offset
        dea[idx] = val
        if dif[idx] is not None and val is not None:
            hist[idx] = dif[idx] - val
    return dif, dea, hist


def atr(klines: list[Kline], period: int = 14) -> list[float | None]:
    """平均真实波幅（Wilder 平滑）。"""
    n = len(klines)
    out: list[float | None] = [None] * n
    if n <= period:
        return out

    trs: list[float] = [0.0] * n
    for i in range(n):
        if i == 0:
            trs[i] = klines[i].high - klines[i].low
        else:
            prev_close = klines[i - 1].close
            trs[i] = max(
                klines[i].high - klines[i].low,
                abs(klines[i].high - prev_close),
                abs(klines[i].low - prev_close),
            )

    first = sum(trs[1: period + 1]) / period
    out[period] = first
    prev = first
    for i in range(period + 1, n):
        prev = (prev * (period - 1) + trs[i]) / period
        out[i] = prev
    return out


def bollinger(
    values: list[float], period: int = 20, num_std: float = 2.0
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    """返回 (下轨, 中轨, 上轨)。"""
    n = len(values)
    mid = sma(values, period)
    lower: list[float | None] = [None] * n
    upper: list[float | None] = [None] * n
    for i in range(n):
        if mid[i] is None:
            continue
        window = values[i - period + 1: i + 1]
        mean = mid[i]
        var = sum((x - mean) ** 2 for x in window) / period
        std = var ** 0.5
        lower[i] = mean - num_std * std
        upper[i] = mean + num_std * std
    return lower, mid, upper


def _last(seq: list[float | None]) -> float | None:
    for v in reversed(seq):
        if v is not None:
            return v
    return None


def _last_n(seq: list[float | None], n: int) -> list[float | None]:
    return seq[-n:] if n > 0 else []


@dataclass
class IndicatorSnapshot:
    """最新一根 K 线上的指标值。"""

    ema20: float | None = None
    ema50: float | None = None
    ema200: float | None = None
    rsi14: float | None = None
    macd_dif: float | None = None
    macd_dea: float | None = None
    macd_hist: float | None = None
    macd_hist_prev: float | None = None
    atr14: float | None = None
    bb_lower: float | None = None
    bb_mid: float | None = None
    bb_upper: float | None = None
    vol_recent_avg: float | None = None
    vol_baseline_avg: float | None = None
    vol_ratio: float | None = None
    extra: dict[str, float] = field(default_factory=dict)

    def atr_pct(self, price: float) -> float | None:
        if self.atr14 is None or price <= 0:
            return None
        return self.atr14 / price * 100.0

    def to_lines(self, price: float) -> list[str]:
        """转成给模型看的文字。"""
        def fmt(v: float | None, digits: int = 2) -> str:
            return "N/A" if v is None else f"{v:.{digits}f}"

        lines = [
            f"EMA20={fmt(self.ema20)}  EMA50={fmt(self.ema50)}  EMA200={fmt(self.ema200)}",
            f"RSI14={fmt(self.rsi14, 2)}",
            f"MACD: DIF={fmt(self.macd_dif, 4)}  DEA={fmt(self.macd_dea, 4)}  "
            f"HIST={fmt(self.macd_hist, 4)}（前一根 HIST={fmt(self.macd_hist_prev, 4)}）",
            f"ATR14={fmt(self.atr14)}（占价格 {fmt(self.atr_pct(price), 2)}%）",
            f"布林带(20,2): 上轨={fmt(self.bb_upper)}  中轨={fmt(self.bb_mid)}  下轨={fmt(self.bb_lower)}",
        ]
        if self.vol_ratio is not None:
            lines.append(
                f"成交量: 最近5根均量={fmt(self.vol_recent_avg, 1)}  "
                f"前20根均量={fmt(self.vol_baseline_avg, 1)}  "
                f"量比={self.vol_ratio:.2f}x"
            )
        return lines


def compute_indicators(klines: list[Kline]) -> IndicatorSnapshot:
    """基于完整 K 线序列计算最新指标。"""
    closes = [k.close for k in klines]
    volumes = [k.volume for k in klines]

    e20 = ema(closes, 20)
    e50 = ema(closes, 50)
    e200 = ema(closes, 200)
    r = rsi(closes, 14)
    dif, dea, hist = macd(closes)
    a = atr(klines, 14)
    bb_l, bb_m, bb_u = bollinger(closes, 20, 2.0)

    hist_prev = None
    if len(hist) >= 2:
        # 找倒数第二个非 None
        seen = 0
        for v in reversed(hist):
            if v is not None:
                if seen == 1:
                    hist_prev = v
                    break
                seen += 1

    snap = IndicatorSnapshot(
        ema20=_last(e20),
        ema50=_last(e50),
        ema200=_last(e200),
        rsi14=_last(r),
        macd_dif=_last(dif),
        macd_dea=_last(dea),
        macd_hist=_last(hist),
        macd_hist_prev=hist_prev,
        atr14=_last(a),
        bb_lower=_last(bb_l),
        bb_mid=_last(bb_m),
        bb_upper=_last(bb_u),
    )

    if len(volumes) >= 25:
        recent = volumes[-5:]
        baseline = volumes[-25:-5]
        snap.vol_recent_avg = sum(recent) / len(recent)
        snap.vol_baseline_avg = sum(baseline) / len(baseline)
        if snap.vol_baseline_avg > 0:
            snap.vol_ratio = snap.vol_recent_avg / snap.vol_baseline_avg

    return snap
