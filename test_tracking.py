# -*- coding: utf-8 -*-
"""测试前瞻追踪：造一条已到期的记录，验证能正确结算。"""

import os
import sys
import tempfile

try:
    if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.path.insert(0, r"C:\Users\lenovo1\Desktop\deepseek大烧货\ai_trader")

import market
import tracking

PROXY = "http://127.0.0.1:7897"


def main() -> int:
    tmp = os.path.join(tempfile.gettempdir(), "_track_test.json")
    if os.path.exists(tmp):
        os.remove(tmp)

    print("[1] 拉取 BTCUSDT 1h K 线")
    klines = market.fetch_klines("BTCUSDT", "1h", 200, proxy=PROXY)
    print(f"    共 {len(klines)} 根，最后一根 {klines[-1].time_str}")

    # 用倒数第 12 根的 open_time 作为预测基准，跨度 4 根 → 早已到期
    base_k = klines[-12]
    print(f"[2] 造一条记录：基准 {base_k.time_str}  价格 {base_k.close}  预测 LONG，跨度 4 根")

    rec = tracking.create_record(
        symbol="BTCUSDT",
        interval="1h",
        horizon_bars=4,
        base_open_time_ms=base_k.open_time,
        price=base_k.close,
        signal="LONG",
        confidence=60,
        stop_price="N/A",
        web_search=False,
    )
    print(f"    应结算时间: {rec['resolve_at_str']}")
    tracking.add_record(tmp, rec)

    print("[3] 结算")
    result = tracking.resolve_pending(tmp, PROXY)
    print(f"    {result}")

    print("[4] 读回结果")
    records = tracking.load_records(tmp)
    for r in records:
        print(f"    resolved={r['resolved']}  "
              f"预测价={r['price_at_prediction']:.2f}  "
              f"结算价={r['price_at_resolve']}  "
              f"涨跌={r['change_pct']}  对错={r['correct']}")
        assert r["resolved"] is True, "没有结算成功"
        assert r["price_at_resolve"] is not None
        expected = (r["price_at_resolve"] / r["price_at_prediction"] - 1) * 100
        assert abs(r["change_pct"] - expected) < 1e-6
        assert r["correct"] == (expected > 0)

    print("[5] 统计")
    stats = tracking.compute_stats(records, leverage=3)
    for line in tracking.stats_to_lines(stats):
        print("    " + line)

    os.remove(tmp)
    print("\n测试通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
