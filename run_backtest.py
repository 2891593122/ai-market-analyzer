# -*- coding: utf-8 -*-
"""
命令行回测入口（支持参数）。

用法：
    py run_backtest.py                        # 用配置文件里的交易对/周期
    py run_backtest.py BTCUSDT 1h 20 4        # 交易对 周期 样本数 预测跨度(根)
"""

import json
import sys

try:
    if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.path.insert(0, r"C:\Users\lenovo1\Desktop\deepseek大烧货\ai_trader")

import backtest

CFG_PATH = r"C:\Users\lenovo1\Desktop\config.json"


def main() -> int:
    with open(CFG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    if not (cfg.get("deepseek_api_key") or "").strip():
        print("没有配置 API Key")
        return 1

    args = sys.argv[1:]
    symbol = args[0].upper() if len(args) > 0 else cfg["symbol"]
    interval = args[1] if len(args) > 1 else cfg["interval"]
    samples = int(args[2]) if len(args) > 2 else 10
    horizon = int(args[3]) if len(args) > 3 else 1
    leverage = float(args[4]) if len(args) > 4 else float(cfg.get("bt_leverage", 3))

    print(
        f"回测: {symbol} {interval}  样本 {samples}  预测跨度 {horizon} 根  "
        f"杠杆 {leverage:g}x  联网=关闭"
    )
    print("=" * 74)

    summary = backtest.run_backtest(
        symbol=symbol,
        interval=interval,
        samples=samples,
        horizon_bars=horizon,
        proxy=cfg.get("proxy"),
        config=cfg,
        leverage=leverage,
        on_progress=lambda s: print(f"  {s}", flush=True),
    )

    print("\n" + "=" * 74)
    print("回测结果")
    print("=" * 74)
    for line in summary.to_lines():
        print(line)

    print("\n" + "-" * 74)
    print(f"{'时间':<18}{'预测':<6}{'置信':<6}{'当时价':<12}{'N根后':<12}{'实际涨跌':<10}{'对错'}")
    print("-" * 74)
    for p in summary.points:
        mark = "✓" if p.correct else ("✗" if p.correct is False else "—")
        print(
            f"{p.time_str:<18}{p.signal_cn:<6}{p.confidence:<6}"
            f"{p.price:<12.2f}{p.future_price:<12.2f}{p.change_pct:>+8.2f}%  {mark}"
        )

    # 把明细存一份，方便以后对比
    out_path = r"C:\Users\lenovo1\Desktop\logs\backtest_last.json"
    try:
        import os
        os.makedirs(r"C:\Users\lenovo1\Desktop\logs", exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump({
                "symbol": summary.symbol,
                "interval": summary.interval,
                "horizon_bars": summary.horizon_bars,
                "leverage": summary.leverage,
                "accuracy": summary.accuracy,
                "directional": summary.directional,
                "correct": summary.correct,
                "simulated_return_pct": summary.simulated_return_pct,
                "liquidations": summary.liquidations,
                "points": [
                    {
                        "time": p.time_str, "signal": p.signal,
                        "confidence": p.confidence, "price": p.price,
                        "future_price": p.future_price,
                        "change_pct": p.change_pct, "correct": p.correct,
                    } for p in summary.points
                ],
            }, f, ensure_ascii=False, indent=2)
        print(f"\n明细已保存: {out_path}")
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
