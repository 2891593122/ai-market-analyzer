# -*- coding: utf-8 -*-
"""用真实 API Key 跑一次完整分析，验证编码修复。"""

import json
import sys

try:
    if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.path.insert(0, r"C:\Users\lenovo1\Desktop\deepseek大烧货\ai_trader")

import analyzer
import market

CFG_PATH = r"C:\Users\lenovo1\Desktop\config.json"


def main() -> int:
    with open(CFG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    key = (cfg.get("deepseek_api_key") or "").strip()
    print(f"API Key: {'已配置 (' + str(len(key)) + ' 字符)' if key else '未配置'}")
    if not key:
        print("跳过：没有 key")
        return 1

    print(f"交易对: {cfg['symbol']}  周期: {cfg['interval']}  联网搜索: {cfg['enable_web_search']}")

    print("\n[1] 读取行情…")
    snap = market.fetch_snapshot(
        cfg["symbol"], cfg["interval"], cfg["kline_limit"], proxy=cfg["proxy"]
    )
    print(f"    最新价 {snap.last_price}  24h {snap.price_change_pct_24h:+.2f}%  K线 {len(snap.klines)} 根")

    print("\n[2] 调用 DeepSeek（可能 30~90 秒）…")
    res = analyzer.run_analysis(snap, cfg, on_progress=lambda s: print(f"    {s}", flush=True))

    print("\n[3] 结果")
    print(f"    SIGNAL={res.signal}  CONFIDENCE={res.confidence}  STOP={res.stop_price}")
    print(f"    耗时 {res.elapsed_seconds:.1f}s  tokens 输入 {res.prompt_tokens} / 输出 {res.completion_tokens}")
    print(f"    引用数 {len(res.citations)}")

    print("\n--- 正文前 500 字符 ---")
    print(res.raw_text[:500])

    # 编码自检：乱码特征字符
    bad_markers = ["ã", "æ", "å", "è", "é", "ç", "ï¼"]
    suspicious = sum(res.raw_text.count(m) for m in bad_markers)
    print(f"\n--- 乱码字符统计: {suspicious} ---")
    if suspicious > 20:
        print("结论: 仍然乱码 ✗")
        return 2
    print("结论: 中文正常 ✓")
    return 0


if __name__ == "__main__":
    sys.exit(main())
