# -*- coding: utf-8 -*-
"""冒烟测试：验证行情读取、指标计算、提示词组装、API 请求格式。"""

from __future__ import annotations

import json
import sys

# 避免 Windows 控制台 GBK 编码报错
try:
    if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import analyzer
import deepseek_api
import market
from indicators import compute_indicators

PROXY = "http://127.0.0.1:7897"


def step(title: str) -> None:
    print("\n" + "=" * 70)
    print(title)
    print("=" * 70)


def main() -> int:
    failures = 0

    # 1. 行情
    step("1. 读取 Binance K 线")
    try:
        snap = market.fetch_snapshot("ETHUSDT", "1h", 200, proxy=PROXY)
        print(f"  交易对      : {snap.symbol} (base={snap.base_asset})")
        print(f"  K线数量     : {len(snap.klines)}")
        print(f"  最新价      : {snap.last_price}")
        print(f"  24h涨跌     : {snap.price_change_pct_24h:+.2f}%")
        print(f"  24h高低     : {snap.high_24h} / {snap.low_24h}")
        print(f"  资金费率    : {snap.funding_rate}")
        print(f"  首根K线时间 : {snap.klines[0].time_str}")
        print(f"  末根K线时间 : {snap.klines[-1].time_str}")
        print("  OK")
    except Exception as exc:  # noqa: BLE001
        print(f"  FAIL: {exc}")
        return 1

    # 2. 指标
    step("2. 计算技术指标")
    try:
        ind = compute_indicators(snap.klines)
        for line in ind.to_lines(snap.last_price):
            print("  " + line)
        print("  OK")
    except Exception as exc:  # noqa: BLE001
        print(f"  FAIL: {exc}")
        failures += 1
        ind = None

    # 3. 提示词
    step("3. 组装提示词")
    try:
        prompt = analyzer.build_user_prompt(snap, ind, 60)  # type: ignore[arg-type]
        print(f"  提示词长度: {len(prompt)} 字符")
        print("  --- 前 900 字符 ---")
        print(prompt[:900])
        print("  ...")
        print("  OK")
    except Exception as exc:  # noqa: BLE001
        print(f"  FAIL: {exc}")
        failures += 1
        prompt = ""

    # 4. API 请求格式（假 key 应返回 401）
    step("4. DeepSeek API 请求格式（使用假 key）")
    try:
        cfg = {
            "deepseek_api_key": "sk-invalid-test-key",
            "deepseek_base_url": "https://api.deepseek.com",
            "deepseek_model": "deepseek-flash",
            "max_tokens": 100,
            "timeout_seconds": 30,
            "enable_web_search": True,
        }
        deepseek_api.analyze("test", "test", cfg)
        print("  FAIL: 假 key 竟然成功了？")
        failures += 1
    except deepseek_api.DeepSeekError as exc:
        msg = str(exc)
        if "401" in msg:
            print("  收到预期的 401（说明请求已到达 DeepSeek，格式基本正确）")
            print(f"  详情: {msg.splitlines()[0]}")
        else:
            print(f"  非预期错误：{msg}")
            failures += 1
    except Exception as exc:  # noqa: BLE001
        print(f"  FAIL: {exc}")
        failures += 1

    # 5. 结果解析
    step("5. 结果解析")
    try:
        sample = """【方向】看涨
【置信度】72
【核心依据】
- 价格站上 EMA200
【新闻要点】
- 某 ETF 净流入（Coindesk，2小时前）
【主要风险】
- 宏观数据超预期
【建议】做多，止损 3120
【一句话结论】短线偏多。

SIGNAL: LONG | CONFIDENCE: 72 | STOP: 3120.5"""
        sig, conf, stop = analyzer.parse_result(sample)
        print(f"  解析结果: signal={sig} confidence={conf} stop={stop}")
        assert (sig, conf, stop) == ("LONG", 72, "3120.5"), "解析结果不正确"
        print("  OK")
    except Exception as exc:  # noqa: BLE001
        print(f"  FAIL: {exc}")
        failures += 1

    step("总结")
    print(f"  失败项: {failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
