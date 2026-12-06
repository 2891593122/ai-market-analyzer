# -*- coding: utf-8 -*-
"""
行情数据模块：从 Binance USDⓈ-M 合约接口读取 K 线、资金费率、24h 行情。

支持 HTTP(S) 代理（国内直连 Binance 会被阻断）。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import requests

FAPI_BASE = "https://fapi.binance.com"

# 允许的周期（Binance 合约接口支持）
VALID_INTERVALS = [
    "1m", "3m", "5m", "15m", "30m",
    "1h", "2h", "4h", "6h", "8h", "12h",
    "1d", "3d", "1w", "1M",
]


class MarketDataError(RuntimeError):
    """行情数据获取失败。"""


@dataclass
class Kline:
    open_time: int          # 毫秒时间戳
    open: float
    high: float
    low: float
    close: float
    volume: float
    close_time: int
    quote_volume: float
    trades: int

    @property
    def time_str(self) -> str:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(self.open_time / 1000))


@dataclass
class MarketSnapshot:
    """一次完整的行情快照，含派生指标所需的一切原始数据。"""

    symbol: str
    interval: str
    klines: list[Kline]
    last_price: float = 0.0
    price_change_pct_24h: float = 0.0
    high_24h: float = 0.0
    low_24h: float = 0.0
    quote_volume_24h: float = 0.0
    funding_rate: float | None = None
    next_funding_time: int | None = None
    mark_price: float | None = None
    index_price: float | None = None
    fetched_at: float = field(default_factory=time.time)

    @property
    def base_asset(self) -> str:
        """从 ETHUSDT 推出 ETH。"""
        for quote in ("USDT", "USDC", "BUSD", "USD"):
            if self.symbol.endswith(quote):
                return self.symbol[: -len(quote)]
        return self.symbol


def _build_session(proxy: str | None) -> requests.Session:
    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0 Safari/537.36"
        ),
        "Accept": "application/json",
    })
    if proxy:
        session.proxies.update({"http": proxy, "https": proxy})
    return session


def _get_json(
    session: requests.Session,
    path: str,
    params: dict[str, Any] | None = None,
    timeout: int = 20,
) -> Any:
    url = FAPI_BASE + path
    try:
        resp = session.get(url, params=params, timeout=timeout)
    except requests.exceptions.ProxyError as exc:
        raise MarketDataError(
            f"代理连接失败：{exc}。请确认 VPN/Clash 已开启，且代理端口与配置一致。"
        ) from exc
    except requests.exceptions.Timeout as exc:
        raise MarketDataError(f"请求超时：{url}") from exc
    except requests.exceptions.RequestException as exc:
        raise MarketDataError(f"网络请求失败：{exc}") from exc
    except OSError as exc:
        # certifi 证书缺失会以 OSError 形式抛出（不是 RequestException）
        raise MarketDataError(
            f"SSL 证书错误：{exc}\n"
            "这是 exe 打包时缺少 CA 证书文件导致的，请使用最新版本 exe。"
        ) from exc

    if resp.status_code != 200:
        raise MarketDataError(
            f"Binance 返回 HTTP {resp.status_code}：{resp.text[:300]}"
        )
    try:
        return resp.json()
    except ValueError as exc:
        raise MarketDataError(f"Binance 返回内容不是 JSON：{resp.text[:300]}") from exc


def fetch_klines(
    symbol: str,
    interval: str = "1h",
    limit: int = 200,
    proxy: str | None = None,
    session: requests.Session | None = None,
) -> list[Kline]:
    """读取最近 limit 根 K 线（按时间升序返回）。"""
    symbol = symbol.upper().strip()
    if interval not in VALID_INTERVALS:
        raise MarketDataError(
            f"不支持的周期：{interval}。可用：{', '.join(VALID_INTERVALS)}"
        )
    limit = max(10, min(int(limit), 1500))

    own_session = session is None
    session = session or _build_session(proxy)
    try:
        raw = _get_json(
            session,
            "/fapi/v1/klines",
            {"symbol": symbol, "interval": interval, "limit": limit},
        )
    finally:
        if own_session:
            session.close()

    if not isinstance(raw, list) or not raw:
        raise MarketDataError(f"{symbol} 未返回 K 线数据，请检查交易对名称。")

    klines: list[Kline] = []
    for item in raw:
        try:
            klines.append(Kline(
                open_time=int(item[0]),
                open=float(item[1]),
                high=float(item[2]),
                low=float(item[3]),
                close=float(item[4]),
                volume=float(item[5]),
                close_time=int(item[6]),
                quote_volume=float(item[7]),
                trades=int(item[8]),
            ))
        except (IndexError, TypeError, ValueError):
            continue

    if not klines:
        raise MarketDataError(f"{symbol} 的 K 线数据解析失败。")
    return klines


def fetch_premium_index(
    symbol: str, proxy: str | None = None, session: requests.Session | None = None
) -> dict[str, Any]:
    """资金费率与标记价格。"""
    own_session = session is None
    session = session or _build_session(proxy)
    try:
        return _get_json(session, "/fapi/v1/premiumIndex", {"symbol": symbol.upper()})
    finally:
        if own_session:
            session.close()


def fetch_24h_ticker(
    symbol: str, proxy: str | None = None, session: requests.Session | None = None
) -> dict[str, Any]:
    own_session = session is None
    session = session or _build_session(proxy)
    try:
        return _get_json(session, "/fapi/v1/ticker/24hr", {"symbol": symbol.upper()})
    finally:
        if own_session:
            session.close()


def fetch_snapshot(
    symbol: str,
    interval: str = "1h",
    limit: int = 200,
    proxy: str | None = None,
) -> MarketSnapshot:
    """一次性抓取 K 线 + 24h 行情 + 资金费率。"""
    symbol = symbol.upper().strip()
    session = _build_session(proxy)
    try:
        klines = fetch_klines(symbol, interval, limit, session=session)
        ticker = fetch_24h_ticker(symbol, session=session)
        try:
            premium = fetch_premium_index(symbol, session=session)
        except MarketDataError:
            premium = {}
    finally:
        session.close()

    last = klines[-1]

    def _f(d: dict, key: str) -> float | None:
        try:
            return float(d[key])
        except (KeyError, TypeError, ValueError):
            return None

    nft = premium.get("nextFundingTime") if premium else None
    try:
        next_funding_time = int(nft) if nft is not None else None
    except (TypeError, ValueError):
        next_funding_time = None

    return MarketSnapshot(
        symbol=symbol,
        interval=interval,
        klines=klines,
        last_price=last.close,
        price_change_pct_24h=_f(ticker, "priceChangePercent") or 0.0,
        high_24h=_f(ticker, "highPrice") or 0.0,
        low_24h=_f(ticker, "lowPrice") or 0.0,
        quote_volume_24h=_f(ticker, "quoteVolume") or 0.0,
        funding_rate=_f(premium, "lastFundingRate") if premium else None,
        next_funding_time=next_funding_time,
        mark_price=_f(premium, "markPrice") if premium else None,
        index_price=_f(premium, "indexPrice") if premium else None,
    )
