# -*- coding: utf-8 -*-
"""
DeepSeek API 客户端。

使用 Chat Completions 接口，开启服务端工具 deepseek_web_search，
让模型可以联网检索最新新闻并附引用作答。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

import requests


class DeepSeekError(RuntimeError):
    """DeepSeek API 调用失败。"""


@dataclass
class LLMResult:
    content: str
    reasoning: str = ""
    citations: list[dict[str, Any]] | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    finish_reason: str = ""

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @property
    def truncated(self) -> bool:
        return self.finish_reason == "length"


def _extract_citations(data: dict[str, Any]) -> list[dict[str, Any]]:
    """尽量从响应里提取搜索引用（不同协议位置不同）。"""
    citations: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") in (
                "web_search_result", "web_search_result_location",
            ):
                citations.append({
                    "title": node.get("title", ""),
                    "url": node.get("url", ""),
                    "site": node.get("site_name", ""),
                    "age": node.get("page_age", ""),
                })
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(data)
    # 去重
    seen = set()
    unique = []
    for c in citations:
        key = (c.get("url"), c.get("title"))
        if key in seen:
            continue
        seen.add(key)
        unique.append(c)
    return unique


def _http_post_stream(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    proxies: dict[str, str] | None,
    timeout: int,
) -> LLMResult:
    """流式请求并聚合正文。"""
    try:
        resp = requests.post(
            url, headers=headers, json=payload,
            proxies=proxies, timeout=timeout, stream=True,
        )
    except requests.exceptions.ProxyError as exc:
        raise DeepSeekError(f"代理连接失败：{exc}") from exc
    except requests.exceptions.Timeout as exc:
        raise DeepSeekError(f"请求超时（{timeout}s），模型可能还在搜索，请重试。") from exc
    except requests.exceptions.RequestException as exc:
        raise DeepSeekError(f"网络请求失败：{exc}") from exc
    except OSError as exc:
        raise DeepSeekError(
            f"SSL 证书错误：{exc}\n"
            "这是 exe 打包缺少 CA 证书导致的，请使用最新版本 exe。"
        ) from exc

    if resp.status_code != 200:
        body = resp.text[:500]
        raise DeepSeekError(_explain_http_error(resp.status_code, body))

    # 关键：SSE 响应头通常不带 charset，requests 会默认按 ISO-8859-1 解码，
    # 导致中文变成「ããæ¹åã」这类乱码。必须强制按 UTF-8 解码。
    resp.encoding = "utf-8"

    text_parts: list[str] = []
    reasoning_parts: list[str] = []
    citations: list[dict[str, Any]] = []
    usage: dict[str, Any] = {}
    finish_reason = ""

    for raw_line in resp.iter_lines(decode_unicode=True):
        if not raw_line:
            continue
        line = raw_line.strip()
        if not line.startswith("data:"):
            continue
        data_str = line[5:].strip()
        if data_str == "[DONE]":
            break
        try:
            chunk = json.loads(data_str)
        except json.JSONDecodeError:
            continue

        if isinstance(chunk.get("usage"), dict):
            usage = chunk["usage"]

        choices = chunk.get("choices") or []
        for choice in choices:
            delta = choice.get("delta") or {}
            if isinstance(delta.get("content"), str):
                text_parts.append(delta["content"])
            if isinstance(delta.get("reasoning_content"), str):
                reasoning_parts.append(delta["reasoning_content"])
            if choice.get("finish_reason"):
                finish_reason = choice["finish_reason"]
            # 有些实现把引用放在 delta 里
            for key in ("citations", "search_results"):
                if isinstance(delta.get(key), list):
                    citations.extend(delta[key])

        citations.extend(_extract_citations(chunk))

    content = "".join(text_parts).strip()
    if finish_reason == "length":
        content += (
            "\n\n[注意] 本次回答因 max_tokens 上限被截断。"
            "请把 config.json 里的 max_tokens 调大（如 6000）。"
        )

    return LLMResult(
        content=content,
        reasoning="".join(reasoning_parts).strip(),
        citations=_dedupe(citations),
        prompt_tokens=int(usage.get("prompt_tokens") or 0),
        completion_tokens=int(usage.get("completion_tokens") or 0),
        finish_reason=finish_reason,
    )


def _http_post_json(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    proxies: dict[str, str] | None,
    timeout: int,
) -> LLMResult:
    try:
        resp = requests.post(
            url, headers=headers, json=payload,
            proxies=proxies, timeout=timeout,
        )
    except requests.exceptions.ProxyError as exc:
        raise DeepSeekError(f"代理连接失败：{exc}") from exc
    except requests.exceptions.Timeout as exc:
        raise DeepSeekError(f"请求超时（{timeout}s），模型可能还在搜索，请重试。") from exc
    except requests.exceptions.RequestException as exc:
        raise DeepSeekError(f"网络请求失败：{exc}") from exc
    except OSError as exc:
        raise DeepSeekError(
            f"SSL 证书错误：{exc}\n"
            "这是 exe 打包缺少 CA 证书导致的，请使用最新版本 exe。"
        ) from exc

    if resp.status_code != 200:
        raise DeepSeekError(_explain_http_error(resp.status_code, resp.text[:500]))

    # 同样强制 UTF-8，避免响应头缺 charset 时中文乱码
    resp.encoding = "utf-8"

    try:
        data = resp.json()
    except ValueError as exc:
        raise DeepSeekError(f"响应不是 JSON：{resp.text[:300]}") from exc

    content = ""
    reasoning = ""
    finish_reason = ""
    choices = data.get("choices") or []
    if choices:
        msg = choices[0].get("message") or {}
        content = msg.get("content") or ""
        reasoning = msg.get("reasoning_content") or ""
        finish_reason = choices[0].get("finish_reason") or ""

    if finish_reason == "length":
        content += (
            "\n\n[注意] 本次回答因 max_tokens 上限被截断。"
            "请把 config.json 里的 max_tokens 调大（如 6000）。"
        )

    usage = data.get("usage") or {}
    return LLMResult(
        content=content.strip(),
        reasoning=reasoning.strip(),
        citations=_dedupe(_extract_citations(data)),
        prompt_tokens=int(usage.get("prompt_tokens") or 0),
        completion_tokens=int(usage.get("completion_tokens") or 0),
        finish_reason=finish_reason,
    )


def _dedupe(citations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen = set()
    out = []
    for c in citations:
        key = (c.get("url"), c.get("title"))
        if not key[0] and not key[1]:
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


def _explain_http_error(status: int, body: str) -> str:
    tips = {
        400: "请求参数有误（可能是模型不支持该工具，或数据格式问题）",
        401: "API Key 无效或未填写，请到 platform.deepseek.com 检查",
        402: "账户余额不足，请到 platform.deepseek.com 充值",
        403: "无权访问（可能未开通该能力）",
        429: "请求太频繁，被限流，请稍后再试",
        500: "DeepSeek 服务端错误，请稍后重试",
        503: "DeepSeek 服务繁忙，请稍后重试",
    }
    return f"DeepSeek API 错误 {status}：{tips.get(status, '未知错误')}\n{body}"


def analyze(
    system_prompt: str,
    user_prompt: str,
    config: dict[str, Any],
    on_progress: Callable[[str], None] | None = None,
) -> LLMResult:
    """
    调用 DeepSeek 做一次分析。

    config 需要包含：deepseek_api_key / deepseek_base_url / deepseek_model /
    max_tokens / timeout_seconds / enable_web_search。
    """
    api_key = (config.get("deepseek_api_key") or "").strip()
    if not api_key:
        raise DeepSeekError(
            "还没有填写 DeepSeek API Key。\n"
            "请到 https://platform.deepseek.com 创建 Key，填入界面右上角的输入框。"
        )

    base_url = (config.get("deepseek_base_url") or "https://api.deepseek.com").rstrip("/")
    model = config.get("deepseek_model") or "deepseek-flash"
    timeout = int(config.get("timeout_seconds") or 180)

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    }

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    tools = []
    if config.get("enable_web_search", True):
        tools = [
            {"type": "deepseek_web_search"},
            {"type": "deepseek_read_url"},
        ]

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": int(config.get("max_tokens") or 2500),
    }
    if tools:
        payload["tools"] = tools

    url = base_url + "/chat/completions"

    if on_progress:
        on_progress("正在请求 DeepSeek（联网搜索可能需要 30~90 秒）…")

    # 先尝试流式（对长任务更稳），失败且是 400 再退回非流式
    try:
        return _http_post_stream(
            url, headers, {**payload, "stream": True}, None, timeout
        )
    except DeepSeekError as exc:
        msg = str(exc)
        if "错误 400" not in msg:
            raise
        if on_progress:
            on_progress("流式请求被拒绝，改用非流式重试…")
        return _http_post_json(
            url, headers, {**payload, "stream": False}, None, timeout
        )
