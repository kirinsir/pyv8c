# browser_check

用 pyv8c 打开公开的浏览器检测站，打印分数和页面上标出的失败项。

环境是 Mac 档案 `profile_path("darwin")`，`geoip=True`，默认代理 `http://127.0.0.1:7890`。页面不再覆盖时区和语言。

在仓库根目录运行：

```powershell
.venv\Scripts\python.exe -X utf8 -B examples/browser_check/sannysoft.py
.venv\Scripts\python.exe -X utf8 -B examples/browser_check/are_you_a_bot.py
.venv\Scripts\python.exe -X utf8 -B examples/browser_check/leakdig.py
.venv\Scripts\python.exe -X utf8 -B examples/browser_check/browserscan.py
.venv\Scripts\python.exe -X utf8 -B examples/browser_check/creepjs.py
.venv\Scripts\python.exe -X utf8 -B examples/browser_check/browserleaks.py
```

macOS 用 `.venv/bin/python`。`--proxy none` 直连，`--timeout` 是单页等待秒数。`browserleaks.py` 的超时按每一子页计算。

结果是 JSON。`navigation_error`、`ready: false` 或 `complete: false` 表示页面没有完成检测，不能把空字段、占位 `0%` 或导航里的 `100%` 当成得分。

CreepJS 现在的正文没有 `trust score`。LeakDig、BrowserScan 的结果区如果一直停在「分析中」或 `---.---.---.---`，JSON 里 `complete` 是 false。BrowserLeaks 这四页没有失败样式，脚本记的是时区、语言、Canvas、WebGL 和 WebRTC 的格子。

采集结束时把当时的页面写到 `html/`。文件是 `sannysoft.html`、`are_you_a_bot.html`、`creepjs.html`、`leakdig.html`、`browserscan.html`，以及 `browserleaks-javascript.html`、`browserleaks-canvas.html`、`browserleaks-webgl.html`、`browserleaks-webrtc.html`。快照去掉了 `script`，并在 `head` 最前面加了指向当前地址的 `<base>`，本地打开时脚本不会重跑，相对地址仍指向原站。Canvas 画出来的像素不在这份 HTML 里。检测没跑完时，存下来的仍是占位页。JSON 的 `html` 是相对本目录的路径。
