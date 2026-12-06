# -*- coding: utf-8 -*-
"""
前瞻追踪（paper tracking）。

与「历史回测」不同：
  - 只在「现在」做预测，等真实时间走过去，再拿真实价格对账。
  - 没有数据泄漏，也没有「搜到今天新闻」的问题。
  - 需要时间累积，跑得越久越可信。

存储：exe 同目录的 tracking.json
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any

import market


# ---------- 时间工具 ----------

def interval_to_ms(interval: str) -> int:
    """把 15m / 1h / 4h / 1d 转成毫秒。"""
    m = re.match(r"^(\d+)([mhdw])$", interval)
    if not m:
        return 3_600_000
    n = int(m.group(1))
    unit = m.group(2)
    mult = {
        "m": 60_000,
        "h": 3_600_000,
        "d": 86_400_000,
        "w": 604_800_000,
    }.get(unit)
    return n * mult if mult else 3_600_000


def ms_to_str(ms: int | None) -> str:
    if not ms:
        return "—"
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ms / 1000))


# ---------- 存储 ----------

def load_records(path: str) -> list[dict[str, Any]]:
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        recs = data.get("records") if isinstance(data, dict) else data
        return recs if isinstance(recs, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def save_records(path: str, records: list[dict[str, Any]]) -> None:
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"records": records}, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


# ---------- 记录 ----------

def create_record(
    symbol: str,
    interval: str,
    horizon_bars: int,
    base_open_time_ms: int,
    price: float,
    signal: str,
    confidence: int,
    stop_price: str,
    web_search: bool,
) -> dict[str, Any]:
    """
    基于「最后一次分析」创建一条待结算记录。

    base_open_time_ms 用最后一根 K 线的开盘时间，保证结算时能和 K 线对齐。
    """
    step = interval_to_ms(interval)
    resolve_at_ms = base_open_time_ms + horizon_bars * step
    now_ms = int(time.time() * 1000)
    rec_id = f"{now_ms}_{symbol}_{interval}"

    return {
        "id": rec_id,
        "created_at_ms": now_ms,
        "created_at_str": ms_to_str(now_ms),
        "kline_open_time_ms": base_open_time_ms,
        "symbol": symbol,
        "interval": interval,
        "horizon_bars": horizon_bars,
        "price_at_prediction": price,
        "signal": signal,
        "confidence": confidence,
        "stop_price": stop_price,
        "web_search": web_search,
        "resolve_at_ms": resolve_at_ms,
        "resolve_at_str": ms_to_str(resolve_at_ms),
        "resolved": False,
        "resolved_at_ms": None,
        "resolved_at_str": None,
        "price_at_resolve": None,
        "change_pct": None,
        "correct": None,
    }


def add_record(path: str, record: dict[str, Any]) -> None:
    records = load_records(path)
    records.append(record)
    save_records(path, records)


# ---------- 结算 ----------

def resolve_pending(path: str, proxy: str | None) -> dict[str, int]:
    """
    结算所有已到期但未结算的记录。

    结算价 = 到期时刻（resolve_at_ms）之后第一根 K 线的收盘价。
    返回 {"resolved": n, "skipped": n, "failed": n}
    """
    records = load_records(path)
    pending = [r for r in records if not r.get("resolved")]
    if not pending:
        return {"resolved": 0, "skipped": 0, "failed": 0}

    now_ms = int(time.time() * 1000)

    # 按 (symbol, interval) 分组，每组只拉一次 K 线
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in pending:
        groups.setdefault((r["symbol"], r["interval"]), []).append(r)

    resolved = 0
    skipped = 0
    failed = 0

    for (symbol, interval), items in groups.items():
        try:
            klines = market.fetch_klines(symbol, interval, 1500, proxy=proxy)
        except market.MarketDataError:
            failed += len(items)
            continue

        # 按开盘时间排序（接口本身已升序，这里保险）
        klines.sort(key=lambda k: k.open_time)

        for r in items:
            target = int(r["resolve_at_ms"])
            if now_ms < target:
                skipped += 1
                continue

            hit = next((k for k in klines if k.open_time >= target), None)
            if hit is None:
                # 到期时间早于可拉取范围（太久没结算）
                failed += 1
                continue

            price = hit.close
            base = float(r["price_at_prediction"])
            change = (price / base - 1) * 100 if base else 0.0

            if r["signal"] == "LONG":
                correct: bool | None = change > 0
            elif r["signal"] == "SHORT":
                correct = change < 0
            else:
                correct = None

            r["price_at_resolve"] = price
            r["change_pct"] = change
            r["correct"] = correct
            r["resolved"] = True
            r["resolved_at_ms"] = hit.close_time
            r["resolved_at_str"] = ms_to_str(hit.close_time)
            resolved += 1

    save_records(path, records)
    return {"resolved": resolved, "skipped": skipped, "failed": failed}


# ---------- 统计 ----------

def compute_stats(records: list[dict[str, Any]], leverage: float = 3.0) -> dict[str, Any]:
    total = len(records)
    resolved = [r for r in records if r.get("resolved")]
    pending = [r for r in records if not r.get("resolved")]

    directional = [r for r in resolved if r["signal"] in ("LONG", "SHORT")]
    neutral = [r for r in resolved if r["signal"] == "NEUTRAL"]
    correct = [r for r in directional if r.get("correct")]

    accuracy = (len(correct) / len(directional) * 100) if directional else None

    fee = 0.08
    sim = 0.0
    liquidations = 0
    for r in directional:
        raw = float(r.get("change_pct") or 0)
        if r["signal"] == "SHORT":
            raw = -raw
        gross = raw * leverage
        net = gross - fee * leverage
        if gross <= -100:
            net = -100.0
            liquidations += 1
        sim += net

    # 按置信度分组
    buckets = {
        "低 (<50)": lambda c: c < 50,
        "中 (50-69)": lambda c: 50 <= c < 70,
        "高 (>=70)": lambda c: c >= 70,
    }
    by_conf: dict[str, dict[str, Any]] = {}
    for name, pred in buckets.items():
        sub = [r for r in directional if pred(r["confidence"])]
        c = sum(1 for r in sub if r.get("correct"))
        by_conf[name] = {
            "directional": len(sub),
            "correct": c,
            "accuracy": (c / len(sub) * 100) if sub else None,
        }

    # 按交易对
    by_symbol: dict[str, dict[str, Any]] = {}
    for r in directional:
        sym = r["symbol"]
        st = by_symbol.setdefault(sym, {"directional": 0, "correct": 0})
        st["directional"] += 1
        if r.get("correct"):
            st["correct"] += 1
    for sym, st in by_symbol.items():
        st["accuracy"] = (
            st["correct"] / st["directional"] * 100 if st["directional"] else None
        )

    return {
        "total": total,
        "resolved": len(resolved),
        "pending": len(pending),
        "directional": len(directional),
        "neutral": len(neutral),
        "correct": len(correct),
        "accuracy": accuracy,
        "simulated_return_pct": sim,
        "liquidations": liquidations,
        "leverage": leverage,
        "by_confidence": by_conf,
        "by_symbol": by_symbol,
    }


def stats_to_lines(stats: dict[str, Any]) -> list[str]:
    lines = []
    lines.append(
        f"累计记录 {stats['total']} 条"
        f"（已结算 {stats['resolved']}，待结算 {stats['pending']}）"
    )
    if stats["accuracy"] is not None:
        lines.append(
            f"方向准确率 {stats['accuracy']:.1f}%"
            f"（{stats['correct']}/{stats['directional']}，中性 {stats['neutral']}）"
        )
    else:
        lines.append("方向准确率 N/A（还没有结算出方向样本）")

    lines.append(
        f"模拟收益（{stats['leverage']:g}x，扣手续费）："
        f"{stats['simulated_return_pct']:+.2f}%"
    )
    if stats["liquidations"]:
        lines.append(f"爆仓 {stats['liquidations']} 次")

    if stats["by_confidence"]:
        lines.append("")
        for name, st in stats["by_confidence"].items():
            acc = st["accuracy"]
            acc_s = f"{acc:.1f}%" if acc is not None else "N/A"
            lines.append(f"  {name}: {st['correct']}/{st['directional']} = {acc_s}")

    if stats["by_symbol"]:
        lines.append("")
        for sym, st in stats["by_symbol"].items():
            acc = st.get("accuracy")
            acc_s = f"{acc:.1f}%" if acc is not None else "N/A"
            lines.append(f"  {sym}: {st['correct']}/{st['directional']} = {acc_s}")

    return lines
