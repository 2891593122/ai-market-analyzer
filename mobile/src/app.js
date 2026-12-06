/* AI 行情分析 — 手机端逻辑
 *
 * 纯前端实现：直接调用 Binance 与 DeepSeek 的 HTTPS 接口。
 * 依赖 Android WebView 的 file:// 跨域放行（见 MainActivity）。
 */

'use strict';

// ==================== 配置 ====================

const DEFAULT_CFG = {
  apiKey: '',
  symbol: 'BTCUSDT',
  interval: '1h',
  horizon: 4,
  leverage: 3,
  webSearch: true,
  tracking: true,
};

let CFG = loadCfg();

function loadCfg() {
  try {
    const raw = localStorage.getItem('aitrader.cfg');
    if (raw) return Object.assign({}, DEFAULT_CFG, JSON.parse(raw));
  } catch (e) { /* ignore */ }
  return Object.assign({}, DEFAULT_CFG);
}

function saveCfg() {
  try { localStorage.setItem('aitrader.cfg', JSON.stringify(CFG)); } catch (e) { /* ignore */ }
}

const $ = (id) => document.getElementById(id);

function fmt(n, d = 2) {
  if (n === null || n === undefined || Number.isNaN(n)) return 'N/A';
  return Number(n).toFixed(d);
}

function fmtPrice(n) {
  if (n === null || n === undefined || Number.isNaN(n)) return 'N/A';
  const v = Number(n);
  if (Math.abs(v) >= 1000) return v.toFixed(2);
  if (Math.abs(v) >= 1) return v.toFixed(4);
  return v.toFixed(6);
}

function tsToStr(ms) {
  const d = new Date(ms);
  const p = (x) => String(x).padStart(2, '0');
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) +
         ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
}

// ==================== 技术指标 ====================

function emaSeries(arr, period) {
  const out = new Array(arr.length).fill(null);
  if (arr.length < period || period <= 0) return out;
  const k = 2 / (period + 1);
  let seed = 0;
  for (let i = 0; i < period; i++) seed += arr[i];
  seed /= period;
  out[period - 1] = seed;
  let prev = seed;
  for (let i = period; i < arr.length; i++) {
    prev = arr[i] * k + prev * (1 - k);
    out[i] = prev;
  }
  return out;
}

function rsiSeries(arr, period = 14) {
  const out = new Array(arr.length).fill(null);
  if (arr.length <= period) return out;
  let gains = 0, losses = 0;
  for (let i = 1; i <= period; i++) {
    const d = arr[i] - arr[i - 1];
    if (d >= 0) gains += d; else losses -= d;
  }
  let ag = gains / period, al = losses / period;
  const calc = (g, l) => l === 0 ? 100 : 100 - 100 / (1 + g / l);
  out[period] = calc(ag, al);
  for (let i = period + 1; i < arr.length; i++) {
    const d = arr[i] - arr[i - 1];
    const gain = d > 0 ? d : 0;
    const loss = d < 0 ? -d : 0;
    ag = (ag * (period - 1) + gain) / period;
    al = (al * (period - 1) + loss) / period;
    out[i] = calc(ag, al);
  }
  return out;
}

function macdSeries(arr, fast = 12, slow = 26, signal = 9) {
  const ef = emaSeries(arr, fast);
  const es = emaSeries(arr, slow);
  const dif = arr.map((_, i) =>
    (ef[i] !== null && es[i] !== null) ? ef[i] - es[i] : null);

  // DEA = EMA(DIF)
  const start = dif.findIndex((v) => v !== null);
  const dea = new Array(arr.length).fill(null);
  const hist = new Array(arr.length).fill(null);
  if (start < 0) return { dif, dea, hist };

  const seg = dif.slice(start).filter((v) => v !== null);
  const deaSeg = emaSeries(seg, signal);
  for (let i = 0; i < deaSeg.length; i++) {
    dea[start + i] = deaSeg[i];
    if (dif[start + i] !== null && deaSeg[i] !== null) {
      hist[start + i] = dif[start + i] - deaSeg[i];
    }
  }
  return { dif, dea, hist };
}

function atrSeries(klines, period = 14) {
  const n = klines.length;
  const out = new Array(n).fill(null);
  if (n <= period) return out;
  const trs = new Array(n).fill(0);
  for (let i = 0; i < n; i++) {
    const k = klines[i];
    if (i === 0) {
      trs[i] = k.high - k.low;
    } else {
      const pc = klines[i - 1].close;
      trs[i] = Math.max(k.high - k.low, Math.abs(k.high - pc), Math.abs(k.low - pc));
    }
  }
  let first = 0;
  for (let i = 1; i <= period; i++) first += trs[i];
  first /= period;
  out[period] = first;
  let prev = first;
  for (let i = period + 1; i < n; i++) {
    prev = (prev * (period - 1) + trs[i]) / period;
    out[i] = prev;
  }
  return out;
}

function bollSeries(arr, period = 20, mult = 2) {
  const n = arr.length;
  const mid = new Array(n).fill(null);
  const up = new Array(n).fill(null);
  const low = new Array(n).fill(null);
  for (let i = period - 1; i < n; i++) {
    let sum = 0;
    for (let j = i - period + 1; j <= i; j++) sum += arr[j];
    const mean = sum / period;
    let vsum = 0;
    for (let j = i - period + 1; j <= i; j++) vsum += (arr[j] - mean) ** 2;
    const std = Math.sqrt(vsum / period);
    mid[i] = mean;
    up[i] = mean + mult * std;
    low[i] = mean - mult * std;
  }
  return { mid, up, low };
}

function lastVal(seq) {
  for (let i = seq.length - 1; i >= 0; i--) {
    if (seq[i] !== null && seq[i] !== undefined) return seq[i];
  }
  return null;
}

function computeIndicators(klines) {
  const closes = klines.map((k) => k.close);
  const volumes = klines.map((k) => k.volume);

  const e20 = lastVal(emaSeries(closes, 20));
  const e50 = lastVal(emaSeries(closes, 50));
  const e200 = lastVal(emaSeries(closes, 200));
  const rsi = lastVal(rsiSeries(closes, 14));
  const { dif, dea, hist } = macdSeries(closes);
  const atr = lastVal(atrSeries(klines, 14));
  const bb = bollSeries(closes, 20, 2);

  // 倒数第二个 hist
  let histPrev = null;
  let seen = 0;
  for (let i = hist.length - 1; i >= 0; i--) {
    if (hist[i] !== null) {
      if (seen === 1) { histPrev = hist[i]; break; }
      seen++;
    }
  }

  let volRecent = null, volBase = null, volRatio = null;
  if (volumes.length >= 25) {
    const recent = volumes.slice(-5);
    const base = volumes.slice(-25, -5);
    volRecent = recent.reduce((a, b) => a + b, 0) / recent.length;
    volBase = base.reduce((a, b) => a + b, 0) / base.length;
    if (volBase > 0) volRatio = volRecent / volBase;
  }

  return {
    ema20: e20, ema50: e50, ema200: e200,
    rsi, dif: lastVal(dif), dea: lastVal(dea), hist: lastVal(hist), histPrev,
    atr,
    bbUp: lastVal(bb.up), bbMid: lastVal(bb.mid), bbLow: lastVal(bb.low),
    volRecent, volBase, volRatio,
  };
}

// ==================== 行情 ====================

const BINANCE_BASE = 'https://fapi.binance.com';

async function fetchKlines(symbol, interval, limit) {
  const url = BINANCE_BASE + '/fapi/v1/klines?symbol=' + encodeURIComponent(symbol) +
              '&interval=' + encodeURIComponent(interval) + '&limit=' + limit;
  const resp = await fetch(url, { cache: 'no-store' });
  if (!resp.ok) {
    throw new Error('Binance 返回 HTTP ' + resp.status + '（手机上如无法访问，请开 VPN）');
  }
  const raw = await resp.json();
  if (!Array.isArray(raw) || !raw.length) {
    throw new Error('Binance 没有返回 K 线，检查交易对是否正确');
  }
  return raw.map((a) => ({
    openTime: Number(a[0]),
    open: Number(a[1]),
    high: Number(a[2]),
    low: Number(a[3]),
    close: Number(a[4]),
    volume: Number(a[5]),
    closeTime: Number(a[6]),
  }));
}

async function fetchTicker(symbol) {
  try {
    const resp = await fetch(
      BINANCE_BASE + '/fapi/v1/ticker/24hr?symbol=' + encodeURIComponent(symbol),
      { cache: 'no-store' });
    if (!resp.ok) return null;
    return await resp.json();
  } catch (e) { return null; }
}

async function fetchFunding(symbol) {
  try {
    const resp = await fetch(
      BINANCE_BASE + '/fapi/v1/premiumIndex?symbol=' + encodeURIComponent(symbol),
      { cache: 'no-store' });
    if (!resp.ok) return null;
    return await resp.json();
  } catch (e) { return null; }
}

// ==================== Prompt ====================

const SYSTEM_PROMPT = `你是一位经验丰富的加密货币合约交易分析师，擅长结合技术面与消息面判断短期方向。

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
【新闻要点】
- 新闻1（来源，时间）
【主要风险】
- 风险1
【建议】做多 / 做空 / 观望；如建议开仓，给出止损价与理由
【一句话结论】……

最后必须单独一行输出机器可读结果，格式严格如下：
SIGNAL: LONG|SHORT|NEUTRAL | CONFIDENCE: 0-100 | STOP: 具体价格或 N/A`;

function buildPrompt(symbol, interval, klines, ind, ticker, funding) {
  const price = klines[klines.length - 1].close;
  const sub = klines.slice(-60);

  const lines = sub.map((k) =>
    tsToStr(k.openTime) + ',' + fmtPrice(k.open) + ',' + fmtPrice(k.high) + ',' +
    fmtPrice(k.low) + ',' + fmtPrice(k.close) + ',' + k.volume.toFixed(1));

  const pos = [];
  if (ind.ema20) pos.push('价格在 EMA20 ' + (price > ind.ema20 ? '上方' : '下方') +
    '（' + ((price / ind.ema20 - 1) * 100).toFixed(2) + '%）');
  if (ind.ema50) pos.push('价格在 EMA50 ' + (price > ind.ema50 ? '上方' : '下方') +
    '（' + ((price / ind.ema50 - 1) * 100).toFixed(2) + '%）');
  if (ind.ema200) pos.push('价格在 EMA200 ' + (price > ind.ema200 ? '上方' : '下方') +
    '（' + ((price / ind.ema200 - 1) * 100).toFixed(2) + '%）');
  if (ind.bbUp && ind.bbLow) {
    const w = ind.bbUp - ind.bbLow;
    if (w > 0) {
      const pct = (price - ind.bbLow) / w * 100;
      pos.push('布林带内位置 ' + pct.toFixed(0) + '%（0=下轨，100=上轨）');
    }
  }

  const chg = ticker ? Number(ticker.priceChangePercent) : null;
  const high = ticker ? Number(ticker.highPrice) : null;
  const low = ticker ? Number(ticker.lowPrice) : null;
  const vol = ticker ? Number(ticker.quoteVolume) : null;

  let fundingLine = '未获取到';
  if (funding && funding.lastFundingRate) {
    fundingLine = (Number(funding.lastFundingRate) * 100).toFixed(4) + '%';
    if (funding.nextFundingTime) {
      fundingLine += '（下次结算 ' + tsToStr(Number(funding.nextFundingTime)) + '）';
    }
  }

  const parts = [
    '【交易对】' + symbol + ' 永续合约（Binance USDT 本位）',
    '【K线周期】' + interval,
    '【当前时间】' + tsToStr(Date.now()),
    '【最新价】' + fmtPrice(price),
    chg !== null ? '【24h 涨跌】' + (chg >= 0 ? '+' : '') + chg.toFixed(2) + '%' : '',
    (high !== null && low !== null) ? '【24h 最高/最低】' + fmtPrice(high) + ' / ' + fmtPrice(low) : '',
    vol !== null ? '【24h 成交额】' + Math.round(vol).toLocaleString() + ' USDT' : '',
    '【资金费率】' + fundingLine,
    '',
    '【价格位置】',
    ...pos.map((x) => '- ' + x),
    '',
    '【最近 ' + sub.length + ' 根 ' + interval + ' K线】',
    '时间(UTC+8),开,高,低,收,量',
    ...lines,
    '',
    '【技术指标（基于最新一根 K 线）】',
    '- EMA20=' + fmt(ind.ema20) + '  EMA50=' + fmt(ind.ema50) + '  EMA200=' + fmt(ind.ema200),
    '- RSI14=' + fmt(ind.rsi),
    '- MACD: DIF=' + fmt(ind.dif, 4) + '  DEA=' + fmt(ind.dea, 4) +
      '  HIST=' + fmt(ind.hist, 4) + '（前一根 HIST=' + fmt(ind.histPrev, 4) + '）',
    '- ATR14=' + fmt(ind.atr) + '（占价格 ' + (ind.atr ? (ind.atr / price * 100).toFixed(2) : 'N/A') + '%）',
    '- 布林带(20,2): 上轨=' + fmt(ind.bbUp) + '  中轨=' + fmt(ind.bbMid) + '  下轨=' + fmt(ind.bbLow),
    ind.volRatio !== null
      ? '- 成交量: 最近5根均量=' + fmt(ind.volRecent, 1) + '  前20根均量=' + fmt(ind.volBase, 1) +
        '  量比=' + ind.volRatio.toFixed(2) + 'x'
      : '',
    '',
    '请先联网搜索该币种最近 24 小时的重大新闻，再结合以上数据给出判断。',
    '记住：最后必须输出 SIGNAL / CONFIDENCE / STOP 这一行。',
  ];
  return parts.filter((x) => x !== '').join('\n');
}

// ==================== DeepSeek ====================

async function callDeepSeek(apiKey, systemPrompt, userPrompt, webSearch, onChunk) {
  const body = {
    model: 'deepseek-flash',
    messages: [
      { role: 'system', content: systemPrompt },
      { role: 'user', content: userPrompt },
    ],
    max_tokens: 6000,
    stream: true,
  };
  if (webSearch) {
    body.tools = [{ type: 'deepseek_web_search' }, { type: 'deepseek_read_url' }];
  }

  let resp;
  try {
    resp = await fetch('https://api.deepseek.com/chat/completions', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': 'Bearer ' + apiKey,
      },
      body: JSON.stringify(body),
    });
  } catch (e) {
    throw new Error('无法连接 DeepSeek：' + e.message);
  }

  if (!resp.ok) {
    let txt = '';
    try { txt = (await resp.text()).slice(0, 300); } catch (e) { /* ignore */ }
    const tips = {
      401: 'API Key 无效或未填写',
      402: '账户余额不足',
      429: '请求太频繁',
      500: '服务端错误',
    };
    throw new Error('DeepSeek 错误 ' + resp.status + '：' + (tips[resp.status] || '未知') + '\n' + txt);
  }

  // 流式读取
  if (resp.body && resp.body.getReader) {
    const reader = resp.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buf = '';
    let text = '';
    let chunkCount = 0;

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });

      let idx;
      while ((idx = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, idx).trim();
        buf = buf.slice(idx + 1);
        if (!line.startsWith('data:')) continue;
        const data = line.slice(5).trim();
        if (data === '[DONE]') return text;
        try {
          const j = JSON.parse(data);
          const ch = (j.choices || [])[0];
          if (ch && ch.delta && typeof ch.delta.content === 'string') {
            text += ch.delta.content;
            chunkCount++;
            if (onChunk && chunkCount % 20 === 0) onChunk(text);
          }
        } catch (e) { /* 忽略解析失败的行 */ }
      }
    }
    return text;
  }

  // 兜底：非流式
  const data = await resp.json();
  const msg = ((data.choices || [])[0] || {}).message || {};
  return msg.content || '';
}

// ==================== 解析 ====================

function parseResult(text) {
  let signal = 'NEUTRAL';
  let confidence = 50;
  let stop = 'N/A';

  const mSig = text.match(/SIGNAL\s*[:：]\s*(LONG|SHORT|NEUTRAL)/i);
  if (mSig) {
    signal = mSig[1].toUpperCase();
  } else {
    const mDir = text.match(/【方向】\s*[:：]?\s*(看涨|看跌|中性)/);
    if (mDir) {
      signal = mDir[1] === '看涨' ? 'LONG' : (mDir[1] === '看跌' ? 'SHORT' : 'NEUTRAL');
    }
  }

  const mConf = text.match(/CONFIDENCE\s*[:：]\s*(\d{1,3})/i);
  if (mConf) confidence = Math.max(0, Math.min(100, parseInt(mConf[1], 10)));

  const mStop = text.match(/STOP\s*[:：]\s*([0-9.,]+|N\/?A)/i);
  if (mStop) stop = mStop[1].replace(/,/g, '');

  return { signal, confidence, stop };
}

// ==================== 追踪 ====================

const TRACK_KEY = 'aitrader.tracking';

function loadTracking() {
  try {
    const raw = localStorage.getItem(TRACK_KEY);
    if (!raw) return [];
    const arr = JSON.parse(raw);
    return Array.isArray(arr) ? arr : [];
  } catch (e) { return []; }
}

function saveTracking(arr) {
  try { localStorage.setItem(TRACK_KEY, JSON.stringify(arr.slice(-500))); } catch (e) { /* ignore */ }
}

function intervalToMs(interval) {
  const m = /^(\d+)([mhdw])$/.exec(interval);
  if (!m) return 3600000;
  const n = parseInt(m[1], 10);
  const mult = { m: 60000, h: 3600000, d: 86400000, w: 604800000 }[m[2]] || 3600000;
  return n * mult;
}

function addTrackingRecord(symbol, interval, horizon, baseOpenTime, price, signal, confidence, stop) {
  if (!CFG.tracking) return;
  const step = intervalToMs(interval);
  const now = Date.now();
  const rec = {
    id: now + '_' + symbol + '_' + interval,
    createdAt: now,
    createdAtStr: tsToStr(now),
    symbol, interval, horizon,
    baseOpenTime,
    price,
    signal, confidence, stop,
    resolveAt: baseOpenTime + horizon * step,
    resolveAtStr: tsToStr(baseOpenTime + horizon * step),
    resolved: false,
    resolvedAtStr: null,
    priceAtResolve: null,
    changePct: null,
    correct: null,
  };
  const arr = loadTracking();
  arr.push(rec);
  saveTracking(arr);
  return rec;
}

async function resolvePending() {
  const arr = loadTracking();
  const pending = arr.filter((r) => !r.resolved);
  if (!pending.length) return { resolved: 0, skipped: 0, failed: 0 };

  const now = Date.now();
  const groups = {};
  pending.forEach((r) => {
    const key = r.symbol + '|' + r.interval;
    (groups[key] = groups[key] || []).push(r);
  });

  let resolved = 0, skipped = 0, failed = 0;

  for (const key of Object.keys(groups)) {
    const items = groups[key];
    const { symbol, interval } = items[0];
    let klines;
    try {
      klines = await fetchKlines(symbol, interval, 1000);
    } catch (e) {
      failed += items.length;
      continue;
    }
    klines.sort((a, b) => a.openTime - b.openTime);

    for (const r of items) {
      if (now < r.resolveAt) { skipped++; continue; }
      const hit = klines.find((k) => k.openTime >= r.resolveAt);
      if (!hit) { failed++; continue; }

      const price = hit.close;
      const change = (price / r.price - 1) * 100;
      r.priceAtResolve = price;
      r.changePct = change;
      if (r.signal === 'LONG') r.correct = change > 0;
      else if (r.signal === 'SHORT') r.correct = change < 0;
      else r.correct = null;
      r.resolved = true;
      r.resolvedAtStr = tsToStr(hit.closeTime);
      resolved++;
    }
  }

  saveTracking(arr);
  return { resolved, skipped, failed };
}

function computeStats(arr) {
  const resolved = arr.filter((r) => r.resolved);
  const pending = arr.filter((r) => !r.resolved);
  const directional = resolved.filter((r) => r.signal === 'LONG' || r.signal === 'SHORT');
  const neutral = resolved.filter((r) => r.signal === 'NEUTRAL');
  const correct = directional.filter((r) => r.correct === true);

  const accuracy = directional.length ? correct.length / directional.length * 100 : null;

  const fee = 0.08;
  let sim = 0, liq = 0;
  directional.forEach((r) => {
    const raw = r.signal === 'SHORT' ? -r.changePct : r.changePct;
    const gross = raw * CFG.leverage;
    let net = gross - fee * CFG.leverage;
    if (gross <= -100) { net = -100; liq++; }
    sim += net;
  });

  return {
    total: arr.length,
    resolved: resolved.length,
    pending: pending.length,
    directional: directional.length,
    neutral: neutral.length,
    correct: correct.length,
    accuracy,
    sim,
    liq,
  };
}

// ==================== 渲染 ====================

function setStatus(msg, cls) {
  const el = $('status');
  el.textContent = msg || '';
  el.className = 'status' + (cls ? ' ' + cls : '');
}

function renderResult(symbol, interval, price, parsed, rawText, elapsed) {
  const box = $('result');
  const dirCn = parsed.signal === 'LONG' ? '▲ 看涨' : (parsed.signal === 'SHORT' ? '▼ 看跌' : '◆ 中性');
  const cls = parsed.signal === 'LONG' ? 'long' : (parsed.signal === 'SHORT' ? 'short' : 'neutral');

  box.innerHTML =
    '<h2>' + symbol + ' ' + interval + '</h2>' +
    '<div><span class="signal ' + cls + '">' + dirCn + '</span>' +
    '<span style="font-size:15px;color:#8b95ad">置信度 ' + parsed.confidence + '%</span></div>' +
    '<div class="meta">价格 ' + fmtPrice(price) +
    ' · 耗时 ' + elapsed.toFixed(1) + 's' +
    (parsed.stop !== 'N/A' ? ' · 止损 ' + parsed.stop : '') + '</div>' +
    '<div class="divider"></div>' +
    '<div class="body-text">' + escapeHtml(rawText) + '</div>';

  box.classList.remove('hidden');
}

function escapeHtml(s) {
  return String(s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

function renderTracking() {
  const arr = loadTracking();
  const st = computeStats(arr);
  const summary = $('track-summary');

  if (!arr.length) {
    summary.textContent = '还没有记录。去「分析」页跑几次，会自动记下来。';
    $('track-list').innerHTML = '';
    return;
  }

  let html = '累计 ' + st.total + ' 条（已结算 ' + st.resolved + '，待结算 ' + st.pending + '）<br>';
  if (st.accuracy !== null) {
    const cls = st.accuracy >= 55 ? 'good' : 'bad';
    html += '方向准确率 <span class="' + cls + '">' + st.accuracy.toFixed(1) + '%</span>' +
            '（' + st.correct + '/' + st.directional + '，中性 ' + st.neutral + '）<br>';
  } else {
    html += '方向准确率：还没结算出方向样本<br>';
  }
  const cls2 = st.sim > 0 ? 'good' : 'bad';
  html += '模拟收益（' + CFG.leverage + 'x）：<span class="' + cls2 + '">' +
          (st.sim >= 0 ? '+' : '') + st.sim.toFixed(2) + '%</span>';
  if (st.liq) html += '，爆仓 ' + st.liq + ' 次';
  summary.innerHTML = html;

  const list = arr.slice().reverse().slice(0, 100);
  $('track-list').innerHTML = list.map((r) => {
    const sigCls = r.signal === 'LONG' ? 'sig-long' : (r.signal === 'SHORT' ? 'sig-short' : 'sig-neutral');
    const sigCn = r.signal === 'LONG' ? '看涨' : (r.signal === 'SHORT' ? '看跌' : '中性');
    let mark = '<span class="wait">待结算</span>';
    let change = '';
    if (r.resolved) {
      if (r.correct === true) mark = '<span class="ok">✓ 对</span>';
      else if (r.correct === false) mark = '<span class="no">✗ 错</span>';
      else mark = '<span class="wait">—</span>';
      change = (r.changePct >= 0 ? '+' : '') + r.changePct.toFixed(2) + '%';
    }
    return '<div class="rec">' +
      '<div class="r1"><span>' + r.createdAtStr + ' · ' + r.symbol + ' ' + r.interval + '</span>' +
      '<span>' + mark + '</span></div>' +
      '<div class="r2">预测 <span class="' + sigCls + '">' + sigCn + '</span>' +
      ' · 置信 ' + r.confidence + '%' +
      ' · 价 ' + fmtPrice(r.price) +
      (change ? ' · 实际 ' + change : '') +
      '</div></div>';
  }).join('');
}

// ==================== 主流程 ====================

let analyzing = false;

async function analyze() {
  if (analyzing) return;

  const apiKey = (CFG.apiKey || '').trim();
  if (!apiKey) {
    setStatus('请先在「设置」里填 DeepSeek API Key', 'error');
    goTab('settings');
    return;
  }

  const symbol = $('symbol').value;
  const interval = $('interval').value;

  CFG.symbol = symbol;
  CFG.interval = interval;
  saveCfg();

  analyzing = true;
  $('btn-analyze').disabled = true;
  $('result').classList.add('hidden');
  setStatus('正在读取 Binance 行情…');
  const t0 = Date.now();

  try {
    const klines = await fetchKlines(symbol, interval, 300);
    const [ticker, funding] = await Promise.all([
      fetchTicker(symbol),
      fetchFunding(symbol),
    ]);

    const price = klines[klines.length - 1].close;
    const ind = computeIndicators(klines);

    setStatus('已获取 ' + klines.length + ' 根 K 线，价格 ' + fmtPrice(price) + '，正在请求 AI…');

    const userPrompt = buildPrompt(symbol, interval, klines, ind, ticker, funding);
    let lastText = '';
    const raw = await callDeepSeek(
      apiKey, SYSTEM_PROMPT, userPrompt, CFG.webSearch,
      (partial) => {
        lastText = partial;
        setStatus('AI 正在作答… 已收到 ' + partial.length + ' 字');
      }
    );

    if (!raw || !raw.trim()) {
      throw new Error('AI 返回了空内容，请重试');
    }

    const parsed = parseResult(raw);
    const elapsed = (Date.now() - t0) / 1000;

    renderResult(symbol, interval, price, parsed, raw, elapsed);
    setStatus('分析完成（' + elapsed.toFixed(1) + 's）', 'ok');

    // 自动记录追踪
    addTrackingRecord(
      symbol, interval, CFG.horizon,
      klines[klines.length - 1].openTime,
      price, parsed.signal, parsed.confidence, parsed.stop
    );
  } catch (e) {
    setStatus(e.message || String(e), 'error');
  } finally {
    analyzing = false;
    $('btn-analyze').disabled = false;
  }
}

// ==================== Tab ====================

function goTab(name) {
  document.querySelectorAll('.tab').forEach((el) => el.classList.remove('active'));
  document.querySelectorAll('#tabbar button').forEach((el) => {
    el.classList.toggle('active', el.dataset.tab === name);
  });
  const tab = $('tab-' + name);
  if (tab) tab.classList.add('active');
  if (name === 'track') renderTracking();
}

// ==================== 初始化 ====================

function init() {
  // 读取配置到界面
  $('api-key').value = CFG.apiKey || '';
  $('horizon').value = CFG.horizon;
  $('leverage').value = CFG.leverage;
  $('web-search').checked = !!CFG.webSearch;
  $('tracking').checked = !!CFG.tracking;
  $('symbol').value = CFG.symbol || 'BTCUSDT';
  $('interval').value = CFG.interval || '1h';

  $('btn-analyze').addEventListener('click', analyze);

  $('btn-save').addEventListener('click', () => {
    CFG.apiKey = $('api-key').value.trim();
    CFG.horizon = Math.max(1, Math.min(48, parseInt($('horizon').value, 10) || 4));
    CFG.leverage = Math.max(1, Math.min(125, parseFloat($('leverage').value) || 3));
    CFG.webSearch = $('web-search').checked;
    CFG.tracking = $('tracking').checked;
    saveCfg();
    $('settings-msg').textContent = '已保存';
    $('settings-msg').className = 'status ok';
    setTimeout(() => { $('settings-msg').textContent = ''; }, 1500);
  });

  $('btn-refresh').addEventListener('click', renderTracking);

  $('btn-resolve').addEventListener('click', async () => {
    const btn = $('btn-resolve');
    btn.disabled = true;
    $('track-summary').textContent = '正在结算…';
    try {
      const r = await resolvePending();
      renderTracking();
      const msg = '结算完成：新结算 ' + r.resolved + ' 条，未到期 ' + r.skipped +
                  ' 条，失败 ' + r.failed + ' 条';
      const el = $('track-summary');
      el.innerHTML = escapeHtml(msg) + '<br><br>' + el.innerHTML;
    } catch (e) {
      $('track-summary').textContent = '结算失败：' + (e.message || e);
    } finally {
      btn.disabled = false;
    }
  });

  // 底部 tab
  document.querySelectorAll('#tabbar button').forEach((el) => {
    el.addEventListener('click', () => goTab(el.dataset.tab));
  });

  renderTracking();
}

document.addEventListener('DOMContentLoaded', init);
