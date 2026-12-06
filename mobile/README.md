# 手机版（Android WebView）

桌面版 AI 行情分析工具的移动端实现：一个极简 Android WebView 壳（`classes.dex` 仅 2.4 KB）+ 纯前端 `src/`，功能与桌面版一致。

## 与桌面版的对比

| 项 | 桌面版 | 手机版 |
| --- | --- | --- |
| 运行形态 | Python + Tkinter 桌面程序 | Android WebView + 前端 |
| 安装包 | `dist/AI行情分析工具.exe` | `ai-market-analyzer-mobile.apk` |
| API Key 存储 | `config.json`（本地文件） | 手机 `localStorage` |
| 网络要求 | 需能访问 Binance（走代理） | 需手机能访问 Binance（开 VPN） |

## 功能

- **分析**：选交易对（BTC / ETH / SOL / BNB / XRP）与周期（15m ~ 1d），拉取 Binance 合约 K 线，交给 DeepSeek 联网判断方向
- **追踪**：每次分析自动记录，到期后结算对账
- **设置**：填写 DeepSeek API Key、预测跨度、模拟杠杆、联网搜索开关

## 前端源码（`src/`）

| 文件 | 说明 |
| --- | --- |
| `index.html` | 三标签页界面（分析 / 追踪 / 设置） |
| `app.js` | 818 行核心逻辑：行情拉取、DeepSeek 调用、本地追踪存储 |
| `style.css` | 深色主题样式 |

`src/` 可直接在浏览器中打开调试，但受跨域限制，实际运行环境为 WebView 或本地服务。

## 构建说明

本目录随附 APK 内的 `AndroidManifest.xml` 供参考。**未提供完整 Android 工程（Gradle）源码**；如需重新打包：

1. 新建 Android 工程，添加一个最小 WebView Activity；
2. 把 `src/` 放入 `assets/`；
3. Activity 加载 `file:///android_asset/index.html`；
4. 按需在 Manifest 中保留网络权限。

## 安全说明

- **没有内置任何 API Key**，Key 由用户在设置页填写，仅保存在手机本地。
- 行情直连 `https://fapi.binance.com`，分析直连 `https://api.deepseek.com`。
- 定位为辅助判断工具，只给结论、不下单、不接触资金。
