# -*- coding: utf-8 -*-
"""
预测回测引擎。

思路：
  对历史上的若干个时点，只用「该时点之前」的 K 线让 AI 预测方向，
  再与该时点之后真实走出的价格对比，统计准确率。

重要限制（必须理解）：
  1. 历史回测无法完全排除「数据泄漏」——模型可能在训练时见过这段行情。
  2. 因此回测时强制关闭联网搜索：否则搜到的是「今天」的新闻，
     而不是预测时点当时的新闻，会造成严重前视偏差。
  3. 回测结果只能作为参考，不能等同于未来表现。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

import analyzer
import deepseek_api
import market
from indicators import compute_indicators

# 回测专用：不提联网、不要求新闻
BACKTEST_SYSTEM_PROMPT = """你是一位加密货币合约交易分析师。请仅根据下面提供的行情数据和技术指标，判断该交易对在接下来 {horizon} 小时内的方向。

要求：
1. 不要提及新闻、消息面或任何外部信息，只依据给定的价格与指标。
2. 严禁编造数据。
3. 如果信号不明确，就给「中性」。
4. 输出格式必须严格如下：

【方向】看涨 / 看跌 / 中性
【置信度】0-100 的整数
【简要依据】
- 依据1
- 依据2
- 依据3
【一句话结论】……

最后单独一行：
SIGNAL: LONG|SHORT|NEUTRAL | CONFIDENCE: 0-100"""


@dataclass
class PredictionPoint:
    index: int              # 在完整 K 线序列中的位置
    time_ms: int
    time_str: str
    price: float            # 预测时点价格
    signal: str
    confidence: int
    future_price: float     # horizon 根之后的价格
    change_pct: float
    correct: bool | None    # NEUTRAL 为 None
    raw_text: str = ""

    @property
    def signal_cn(self) -> str:
        return {"LONG": "看涨", "SHORT": "看跌", "NEUTRAL": "中性"}.get(
            self.signal, self.signal
        )


@dataclass
class BacktestSummary:
    symbol: str
    interval: str
    horizon_bars: int
    leverage: float = 1.0
    total_points: int = 0
    directional: int = 0        # LONG + SHORT 数量
    neutral: int = 0
    correct: int = 0
    accuracy: float | None = None
    simulated_return_pct: float = 0.0
    liquidations: int = 0       # 爆仓次数
    by_confidence: dict[str, dict[str, Any]] = field(default_factory=dict)
    points: list[PredictionPoint] = field(default_factory=list)
    elapsed_seconds: float = 0.0
    total_tokens: int = 0

    def to_lines(self) -> list[str]:
        lines = []
        lines.append(f"回测对象：{self.symbol}  {self.interval}  预测跨度 {self.horizon_bars} 根")
        lines.append(
            f"样本点：{self.total_points} 个（方向明确 {self.directional}，中性 {self.neutral}）"
        )
        if self.accuracy is not None:
            lines.append(f"方向准确率：{self.accuracy:.1f}%（{self.correct}/{self.directional}）")
        else:
            lines.append("方向准确率：无有效样本")
        lines.append(
            f"模拟累计收益（{self.leverage:g}x 杠杆、扣双边手续费）："
            f"{self.simulated_return_pct:+.2f}%"
        )
        if self.liquidations:
            lines.append(f"其中爆仓：{self.liquidations} 次（单笔亏光本金）")
        lines.append(f"总耗时：{self.elapsed_seconds:.1f}s  总 tokens：{self.total_tokens}")
        if self.by_confidence:
            lines.append("")
            lines.append("按置信度分组：")
            for bucket, stat in self.by_confidence.items():
                acc = stat.get("accuracy")
                acc_s = f"{acc:.1f}%" if acc is not None else "N/A"
                lines.append(
                    f"  {bucket}: {stat['correct']}/{stat['directional']} = {acc_s}"
                )
        return lines


def _build_backtest_prompt(
    symbol: str,
    interval: str,
    klines: list[market.Kline],
    horizon_bars: int,
    prompt_klines: int = 60,
) -> str:
    """
    只使用 klines 提供的历史数据（调用方保证不包含未来）。

    horizon_bars 会同时作为「预测跨度」写进提示词。
    """
    sub = klines[-prompt_klines:]
    price = sub[-1].close
    ind = compute_indicators(klines)

    kline_lines = ["时间(UTC+8),开,高,低,收,量"]
    for k in sub:
        kline_lines.append(
            f"{k.time_str},{analyzer._num(k.open)},{analyzer._num(k.high)},"
            f"{analyzer._num(k.low)},{analyzer._num(k.close)},{analyzer._num(k.volume, 1)}"
        )

    pos_desc: list[str] = []
    if ind.ema20 is not None:
        pos_desc.append(
            f"价格在 EMA20 {'上方' if price > ind.ema20 else '下方'}"
            f"（{(price / ind.ema20 - 1) * 100:+.2f}%）"
        )
    if ind.ema50 is not None:
        pos_desc.append(
            f"价格在 EMA50 {'上方' if price > ind.ema50 else '下方'}"
            f"（{(price / ind.ema50 - 1) * 100:+.2f}%）"
        )
    if ind.ema200 is not None:
        pos_desc.append(
            f"价格在 EMA200 {'上方' if price > ind.ema200 else '下方'}"
            f"（{(price / ind.ema200 - 1) * 100:+.2f}%）"
        )
    if ind.bb_upper and ind.bb_lower:
        width = ind.bb_upper - ind.bb_lower
        if width > 0:
            pct = (price - ind.bb_lower) / width * 100
            pos_desc.append(f"布林带内位置 {pct:.0f}%（0=下轨，100=上轨）")

    parts = [
        f"【交易对】{symbol} 永续合约（Binance USDT 本位）",
        f"【K线周期】{interval}",
        f"【预测时点】{sub[-1].time_str} (UTC+8)",
        f"【当前价】{analyzer._num(price)}",
        f"【预测跨度】接下来 {horizon_bars} 小时（{horizon_bars} 根 {interval} K线）",
        "",
        "【价格位置】",
        *[f"- {x}" for x in pos_desc],
        "",
        f"【最近 {len(sub)} 根 {interval} K线】",
        *kline_lines,
        "",
        "【技术指标】",
        *[f"- {x}" for x in ind.to_lines(price)],
        "",
        f"请判断接下来 {horizon_bars} 小时内价格会上涨、下跌还是横盘。",
        "最后必须输出 SIGNAL / CONFIDENCE 这一行。",
    ]
    return "\n".join(parts)


def run_backtest(
    symbol: str,
    interval: str,
    samples: int,
    horizon_bars: int,
    proxy: str | None,
    config: dict[str, Any],
    lookback_bars: int = 200,
    prompt_klines: int = 60,
    leverage: float = 1.0,
    on_progress: Callable[[str], None] | None = None,
) -> BacktestSummary:
    """
    执行历史回测。

    samples: 采样多少个预测时点
    horizon_bars: 预测多少根 K 线之后的价格
    lookback_bars: 每个时点用多少根历史 K 线算指标
    leverage: 模拟杠杆倍数（影响收益与爆仓判定）
    """
    t0 = time.time()
    samples = max(1, min(int(samples), 100))
    horizon_bars = max(1, int(horizon_bars))
    leverage = max(1.0, min(float(leverage), 125.0))

    if on_progress:
        on_progress(f"正在拉取 {symbol} {interval} 历史 K 线（最多 1500 根）…")

    klines = market.fetch_klines(symbol, interval, 1500, proxy=proxy)
    n = len(klines)

    min_pos = lookback_bars
    max_pos = n - horizon_bars
    if max_pos <= min_pos:
        raise ValueError(
            f"K 线太少（{n} 根），无法回测。需要至少 {lookback_bars + horizon_bars + 1} 根。"
        )

    available = max_pos - min_pos
    step = max(1, available // samples)
    positions = list(range(min_pos, max_pos, step))[:samples]
    if not positions:
        raise ValueError("无法选出有效的回测时点。")

    # 回测必须关闭联网搜索：否则搜到的是「当前」新闻，造成前视偏差
    bt_config = dict(config)
    bt_config["enable_web_search"] = False
    bt_config["max_tokens"] = int(config.get("max_tokens") or 2500)

    summary = BacktestSummary(
        symbol=symbol,
        interval=interval,
        horizon_bars=horizon_bars,
        leverage=leverage,
    )

    for i, pos in enumerate(positions, 1):
        hist = klines[max(0, pos - lookback_bars): pos]   # 严格截止到 pos-1
        if len(hist) < 30:
            continue
        current = hist[-1].close
        # 未来价格：pos 之后第 horizon_bars 根的收盘
        future_idx = min(pos + horizon_bars - 1, n - 1)
        future_price = klines[future_idx].close
        change_pct = (future_price / current - 1) * 100

        if on_progress:
            on_progress(
                f"回测进度 {i}/{len(positions)}：{hist[-1].time_str}  "
                f"价格 {current:.4f}"
            )

        user_prompt = _build_backtest_prompt(
            symbol, interval, hist, horizon_bars, prompt_klines
        )
        system_prompt = BACKTEST_SYSTEM_PROMPT.format(horizon=horizon_bars)

        try:
            llm = deepseek_api.analyze(system_prompt, user_prompt, bt_config)
        except deepseek_api.DeepSeekError as exc:
            if on_progress:
                on_progress(f"第 {i} 个点失败，跳过：{exc}")
            continue

        signal, confidence, _ = analyzer.parse_result(llm.content or "")

        if signal == "LONG":
            correct = change_pct > 0
        elif signal == "SHORT":
            correct = change_pct < 0
        else:
            correct = None

        summary.points.append(PredictionPoint(
            index=pos,
            time_ms=klines[pos - 1].open_time,
            time_str=hist[-1].time_str,
            price=current,
            signal=signal,
            confidence=confidence,
            future_price=future_price,
            change_pct=change_pct,
            correct=correct,
            raw_text=llm.content or "",
        ))
        summary.total_tokens += llm.total_tokens

    # ---- 统计 ----
    summary.total_points = len(summary.points)
    summary.directional = sum(1 for p in summary.points if p.signal in ("LONG", "SHORT"))
    summary.neutral = sum(1 for p in summary.points if p.signal == "NEUTRAL")
    summary.correct = sum(1 for p in summary.points if p.correct is True)
    if summary.directional > 0:
        summary.accuracy = summary.correct / summary.directional * 100

    # 模拟收益：按杠杆放大，手续费按名义仓位（taker 双边 0.08%）
    FEE_PCT = 0.08
    sim = 0.0
    liquidations = 0
    for p in summary.points:
        if p.signal == "LONG":
            raw = p.change_pct
        elif p.signal == "SHORT":
            raw = -p.change_pct
        else:
            continue

        gross = raw * leverage          # 价格变动 × 杠杆 = 相对本金的毛收益
        cost = FEE_PCT * leverage       # 手续费也随杠杆放大
        net = gross - cost

        # 爆仓：亏损达到或超过本金 100%
        if gross <= -100.0:
            net = -100.0
            liquidations += 1

        sim += net

    summary.simulated_return_pct = sim
    summary.liquidations = liquidations

    # 按置信度分桶
    buckets = {
        "低置信度 (<50)": lambda c: c < 50,
        "中置信度 (50-69)": lambda c: 50 <= c < 70,
        "高置信度 (>=70)": lambda c: c >= 70,
    }
    for name, pred in buckets.items():
        subset = [p for p in summary.points if pred(p.confidence) and p.correct is not None]
        if not subset:
            summary.by_confidence[name] = {"directional": 0, "correct": 0, "accuracy": None}
            continue
        c = sum(1 for p in subset if p.correct)
        summary.by_confidence[name] = {
            "directional": len(subset),
            "correct": c,
            "accuracy": c / len(subset) * 100,
        }

    summary.elapsed_seconds = time.time() - t0
    return summary
