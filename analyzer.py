# -*- coding: utf-8 -*-
"""
分析编排：把行情 + 指标组装成提示词，调用 DeepSeek，再解析出结构化结论。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import deepseek_api
from indicators import IndicatorSnapshot, compute_indicators
from market import MarketSnapshot

SYSTEM_PROMPT = """你是一位经验丰富的加密货币合约交易分析师，擅长结合技术面与消息面判断短期方向。

你的任务是：根据用户提供的实时行情数据和技术指标，并联网搜索最新新闻，判断该交易对在接下来 1~4 小时内的走势。

工作原则：
1. 必须联网搜索最近 24 小时内与该币种、加密市场相关的新闻（监管政策、ETF 资金流、交易所动态、宏观数据、巨鲸动向、安全事件等）。
2. 新闻只是参考，不能因为一条新闻就推翻技术面；如果技术面与消息面冲突，要明确指出冲突点。
3. 严禁编造数据。看不到的信息就写"未获取到"。
4. 注意区分"已经发生的价格反应"和"尚未定价的信息"。
5. 如果信号不明确，就给出"中性"，不要为了给结论而给结论。

输出必须严格使用以下格式（中文）：

【方向】看涨 / 看跌 / 中性
【置信度】0-100 的整数
【核心依据】
- 依据1
- 依据2
- ...
【新闻要点】
- 新闻1（来源，时间）
- ...
（没有有效新闻时写：未检索到有效新闻）
【主要风险】
- 风险1
- ...
【建议】做多 / 做空 / 观望；如建议开仓，给出止损价与理由
【一句话结论】……

最后必须单独一行输出机器可读结果，格式严格如下：
SIGNAL: LONG|SHORT|NEUTRAL | CONFIDENCE: 0-100 | STOP: 具体价格或 N/A"""


@dataclass
class AnalysisResult:
    raw_text: str
    signal: str                 # LONG / SHORT / NEUTRAL
    confidence: int             # 0-100
    stop_price: str             # 价格或 N/A
    citations: list[dict[str, Any]] = field(default_factory=list)
    reasoning: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    elapsed_seconds: float = 0.0
    snapshot_summary: dict[str, Any] = field(default_factory=dict)

    @property
    def signal_cn(self) -> str:
        return {"LONG": "看涨", "SHORT": "看跌", "NEUTRAL": "中性"}.get(
            self.signal, self.signal
        )


def _fmt_price(v: float | None, digits: int = 6) -> str:
    if v is None:
        return "N/A"
    if abs(v) >= 1000:
        return f"{v:,.2f}"
    if abs(v) >= 1:
        return f"{v:.4f}"
    return f"{v:.{digits}f}"


def _num(v: float, digits: int = 6) -> str:
    """
    纯数字格式化：不带千分位逗号、去掉多余的尾随 0。

    专门用于 CSV 风格的 K 线表格——如果这里出现逗号，
    会和列分隔符冲突，导致模型把 1,767.40 读成两列。
    """
    s = f"{v:.{digits}f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def _fmt_ts(ms: int | None) -> str:
    if not ms:
        return "N/A"
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ms / 1000))


def build_user_prompt(
    snap: MarketSnapshot,
    ind: IndicatorSnapshot,
    kline_count: int = 60,
) -> str:
    """把行情与指标拼成给模型看的文本。"""
    price = snap.last_price
    klines = snap.klines[-kline_count:]

    # 位置关系描述，帮助模型快速定位
    pos_desc: list[str] = []
    if ind.ema20 is not None:
        rel = "上方" if price > ind.ema20 else "下方"
        pos_desc.append(f"价格在 EMA20 {rel}（{(price / ind.ema20 - 1) * 100:+.2f}%）")
    if ind.ema50 is not None:
        rel = "上方" if price > ind.ema50 else "下方"
        pos_desc.append(f"价格在 EMA50 {rel}（{(price / ind.ema50 - 1) * 100:+.2f}%）")
    if ind.ema200 is not None:
        rel = "上方" if price > ind.ema200 else "下方"
        pos_desc.append(f"价格在 EMA200 {rel}（{(price / ind.ema200 - 1) * 100:+.2f}%）")
    if ind.bb_upper is not None and ind.bb_lower is not None and ind.bb_mid is not None:
        if price >= ind.bb_upper:
            pos_desc.append("价格触及/突破布林上轨（超买区）")
        elif price <= ind.bb_lower:
            pos_desc.append("价格触及/跌破布林下轨（超卖区）")
        else:
            width = ind.bb_upper - ind.bb_lower
            pct = (price - ind.bb_lower) / width * 100 if width > 0 else 50
            pos_desc.append(f"价格位于布林带内 {pct:.0f}% 位置（0%=下轨，100%=上轨）")

    # K 线表（必须用纯数字，不能有千分位逗号）
    kline_lines = ["时间(UTC+8),开,高,低,收,量"]
    for k in klines:
        kline_lines.append(
            f"{k.time_str},{_num(k.open)},{_num(k.high)},"
            f"{_num(k.low)},{_num(k.close)},{_num(k.volume, 1)}"
        )

    funding_line = "未获取到"
    if snap.funding_rate is not None:
        funding_line = f"{snap.funding_rate * 100:+.4f}%"
        if snap.next_funding_time:
            funding_line += f"（下次结算 {_fmt_ts(snap.next_funding_time)}）"

    parts = [
        "【交易对】" + snap.symbol + " 永续合约（Binance USDT 本位）",
        f"【K线周期】{snap.interval}",
        f"【当前时间】{time.strftime('%Y-%m-%d %H:%M', time.localtime())} (UTC+8)",
        f"【最新价】{_num(price)}",
        f"【24h 涨跌】{snap.price_change_pct_24h:+.2f}%",
        f"【24h 最高/最低】{_num(snap.high_24h)} / {_num(snap.low_24h)}",
        f"【24h 成交额】{snap.quote_volume_24h:,.0f} USDT",
        f"【资金费率】{funding_line}",
        "",
        "【价格位置】",
        *[f"- {x}" for x in pos_desc],
        "",
        f"【最近 {len(klines)} 根 {snap.interval} K线】",
        *kline_lines,
        "",
        "【技术指标（基于最新一根 K 线）】",
        *[f"- {x}" for x in ind.to_lines(price)],
        "",
        "请先联网搜索该币种最近 24 小时的重大新闻，再结合以上数据给出判断。",
        "记住：最后必须输出 SIGNAL / CONFIDENCE / STOP 这一行。",
    ]
    return "\n".join(parts)


_SIGNAL_RE = re.compile(
    r"SIGNAL\s*[:：]\s*(LONG|SHORT|NEUTRAL)", re.IGNORECASE
)
_CONF_RE = re.compile(r"CONFIDENCE\s*[:：]\s*(\d{1,3})", re.IGNORECASE)
_STOP_RE = re.compile(r"STOP\s*[:：]\s*([0-9.,]+|N/?A)", re.IGNORECASE)
_DIRECTION_RE = re.compile(r"【方向】\s*[:：]?\s*(看涨|看跌|中性)")


def parse_result(raw: str) -> tuple[str, int, str]:
    """从模型输出中解析方向、置信度、止损。"""
    signal = "NEUTRAL"
    confidence = 50
    stop = "N/A"

    m = _SIGNAL_RE.search(raw)
    if m:
        signal = m.group(1).upper()
    else:
        # 兜底：看中文【方向】
        m2 = _DIRECTION_RE.search(raw)
        if m2:
            signal = {"看涨": "LONG", "看跌": "SHORT", "中性": "NEUTRAL"}[m2.group(1)]

    m = _CONF_RE.search(raw)
    if m:
        confidence = max(0, min(100, int(m.group(1))))

    m = _STOP_RE.search(raw)
    if m:
        stop = m.group(1).replace(",", "")

    return signal, confidence, stop


def run_analysis(
    snap: MarketSnapshot,
    config: dict[str, Any],
    on_progress: Callable[[str], None] | None = None,
) -> AnalysisResult:
    """完整流程：算指标 → 拼提示词 → 调模型 → 解析。"""
    t0 = time.time()

    if on_progress:
        on_progress("正在计算技术指标…")
    ind = compute_indicators(snap.klines)

    if on_progress:
        on_progress("正在组装提示词…")
    user_prompt = build_user_prompt(
        snap, ind, kline_count=int(config.get("prompt_klines") or 60)
    )

    result = deepseek_api.analyze(SYSTEM_PROMPT, user_prompt, config, on_progress)

    if not result.content:
        raise deepseek_api.DeepSeekError(
            "模型返回了空内容。可能是被内容安全策略拦截，或请求参数有问题。"
        )

    signal, confidence, stop = parse_result(result.content)

    return AnalysisResult(
        raw_text=result.content,
        signal=signal,
        confidence=confidence,
        stop_price=stop,
        citations=result.citations or [],
        reasoning=result.reasoning,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        elapsed_seconds=time.time() - t0,
        snapshot_summary={
            "symbol": snap.symbol,
            "interval": snap.interval,
            "last_price": snap.last_price,
            "change_24h_pct": snap.price_change_pct_24h,
            "funding_rate": snap.funding_rate,
            "ema20": ind.ema20,
            "ema50": ind.ema50,
            "ema200": ind.ema200,
            "rsi14": ind.rsi14,
            "atr14": ind.atr14,
            "vol_ratio": ind.vol_ratio,
        },
    )
