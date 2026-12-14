# LiveSub-Hub

100% 本地离线的 **游戏直播双语字幕 + 局域网手机翻译中枢**。

* **PC 端**：抓系统内录 → 双轨抗噪 VAD → speech.cpp 识别 → Hy-MT3 翻译 → PySide6 游戏 HUD 悬浮字幕
* **手机端**：扫码打开 Web 界面，当作第二块字幕屏或随身翻译台
* **第三方 App**：提供 OpenAI 兼容接口，沉浸式翻译 / 屏幕翻译工具 / iOS 快捷指令都能直接接

全程不联网、不上传、显存占用约 3.3 GB。

---

## 一、一键启动

| 场景 | 双击运行 | 说明 |
| --- | --- | --- |
| 完整桌面版（推荐） | `start.bat` | 网关 + 引擎 + 内录 + HUD 悬浮窗 + 托盘 |
| 只给手机当服务器 | `start_headless.bat` | 后台挂机，不显示悬浮窗 |
| 终端调试 | `.venv\Scripts\python.exe -m app.main --cli` | 把双语流直接打印到终端 |

`start.bat` 会自动检查 `.venv`，缺少 `config.yaml` 时从 `config.example.yaml` 拷贝一份。
首次运行需先安装依赖：

```powershell
uv sync
```

没有 `uv` 时：

```powershell
python -m venv .venv
.venv\Scripts\pip install -e .
```

### 默认全局快捷键

快捷键通过 Windows 原生 `RegisterHotKey` 注册，**不使用任何低级键盘钩子**，不会被游戏反作弊误报，也不需要管理员权限。

| 快捷键 | 作用 |
| --- | --- |
| `Ctrl + Alt + T` | 开关鼠标穿透（开启后点击直接落到游戏窗口） |
| `Ctrl + Alt + P` | 暂停 / 恢复音频监听 |
| `Ctrl + Alt + H` | 隐藏 / 显示字幕悬浮窗 |

若某个组合键已被其他软件占用，程序不会崩溃：日志里会记一条警告，托盘弹出气泡提示。

### 悬浮窗怎么用

* 鼠标移入窗口 → 顶部浮出工具栏（暂停、识别模型、术语预设、显示模式、条数、VAD 灵敏度、底框透明度、音频设备、手机配对、鼠标穿透）
* 直接拖拽移动；拖右边缘 / 下边缘 / 右下角调整大小
* 位置、大小、字号、透明度、显示模式等偏好自动记忆在 `ui_state.json`
* **拉伸字幕框**：拖右边缘调宽度、拖下边缘调高度、拖右下角同时调整；拉高后高度保持为你设定的下限（字幕少时不回缩），拉回原高度以下即恢复自动贴合内容；托盘「重置位置」同时恢复自动高度
* 默认 8 秒没有新字幕自动淡出，新字幕、状态变更或鼠标移入时立刻恢复
* 底框透明度可以拉到 0%（纯浮空字幕），字幕自带黑色描边，在白色闪光和高饱和画面上依然清晰

---

## 二、手机局域网扫码连接

1. PC 上启动 `start.bat`，首次运行会弹出或托盘里点「打开手机配对二维码」。
2. 弹窗里选择手机能访问的局域网地址（优先 `192.168.x.x`），用手机相机或微信扫二维码。
3. 手机浏览器打开后有两个标签页：
   * **字幕屏**：与 PC 同步的实时双语字幕，可远程暂停、切模型、换预设、调 VAD
   * **翻译台**：文本翻译、上传音频翻译、实时录音翻译

手机和电脑必须在同一局域网。若扫不开，先放行防火墙端口。

### 放行 Windows Defender 防火墙（管理员 PowerShell，一条命令）

```powershell
New-NetFirewallRule -DisplayName "LiveSub-Hub 8000" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private
```

### 手机实时录麦的注意事项

浏览器只在**安全上下文**（HTTPS 或 localhost）开放麦克风。手机通过 `http://192.168.x.x:8000` 访问时不属于安全上下文，页面会自动把录音按钮置灰并提示：

> 当前非安全上下文，无法实时录麦；请改用上方「上传音频」，或为服务配置本地 HTTPS。

此时用「上传音频」即可完成同样的识别 + 翻译；文本翻译和字幕屏不受影响。

---

## 三、第三方 App 接入

网关地址（Base URL）形如 `http://192.168.3.107:8000`，二维码弹窗里有「复制接口 Base URL」按钮。
如果 `config.yaml` / `.env` 里配置了 `auth_token`，请求要带 `Authorization: Bearer <token>`。

### 1. 沉浸式翻译（自定义 OpenAI 兼容接口）

在沉浸式翻译的「设置 → 翻译服务 → 自定义」里填：

| 字段 | 填写内容 |
| --- | --- |
| 服务类型 | OpenAI 兼容接口 |
| 接口地址 / Base URL | `http://192.168.3.107:8000/v1` |
| API Key | 留空；若配置了口令则填口令 |
| 模型 | `hy-mt3-1.8b` |
| 温度 | 0.7 |
| 提示词 | 留空即可（服务端会自动剥离 `system` 角色并按 Hy-MT3 官方格式重建） |

服务端行为：自动识别目标语种（`system` 里写「翻译成中文」「translate into English」都能识别），
丢弃 `system` 消息，只把最后一条 `user` 文本按官方单轮格式送进 Hy-MT3，流式与非流式都支持。

### 2. iOS 快捷指令（调用 `/api/translate`）

新建快捷指令 → 添加「获取 URL 内容」动作：

| 字段 | 填写内容 |
| --- | --- |
| URL | `http://192.168.3.107:8000/api/translate` |
| 方法 | `POST` |
| 请求头 | `Content-Type: application/json`（有口令再加 `Authorization: Bearer <token>`） |
| 请求体 | JSON：`{"text": "要翻译的文本", "target_lang": "中文"}` |

可选字段：

```json
{
  "text": "Rotate to the objective and hold the flank.",
  "target_lang": "中文",
  "source_lang": "auto",
  "preset": "fps_en",
  "use_context": false
}
```

返回：

```json
{
  "text": "Rotate to the objective and hold the flank.",
  "translation": "轮换前往目标点并守住侧翼。",
  "target_lang": "中文",
  "glossary_terms": 2,
  "latency_ms": 96.4
}
```

把返回的 `translation` 用「显示文本」或「朗读文本」输出即可。

### 3. 其他可用接口

| 接口 | 用途 |
| --- | --- |
| `POST /v1/chat/completions` | OpenAI 兼容翻译代理（自动剥离 `system`，支持 `stream: true/false`） |
| `POST /v1/audio/transcriptions` | 语音识别，可加 `translate_to=zh` 一步返回双语 |
| `GET /api/status` | 引擎状态、当前模型、流水线计数 |
| `POST /api/asr/mode` | 热切换识别模型（切换中重复请求返回 409） |
| `GET /api/qr.png` | 配对二维码 PNG |
| `WS /ws/subtitles` | 实时字幕推送（先原文、后按 `utterance_id` 回填译文） |

---

## 四、自定义游戏术语与日语读音

术语放在 `presets/*.yaml`，共三类字段：

```yaml
name: jp_vtuber_game
label: 日语 VTuber 游戏

# 1) Haas 日语模型的读音/写法映射（仅 Haas 支持，Cohere 模型不会收到该字段）
asr_keywords:
  - "実況=じっきょう"     # 写法=读音
  - "配信=はいしん"
  - "凸=とつ"
  - "リスナー"            # 只给写法，让模型自行决定读音

# 2) Hy-MT3 术语表：源词 翻译成 目标词
glossary:
  - source: "実況"
    target: "实况"
  - source: "配信"
    target: "直播"
  - source: "凸"
    target: "串门"

default_target_lang: 中文
```

要点：

* `asr_keywords` **只对 Haas-ja 模型生效**。Cohere 模型不支持 `keywords[]`，服务端严禁下发，混用会直接报错。
* `glossary` 在翻译时**按命中注入**：只有源文本里实际出现的词条才会进提示词，并且词条目标语种必须与本次 `target_lang` 同向，避免跨语向串词。
* 改完保存即可，手机端和悬浮窗的「术语预设」下拉框会自动出现新预设，无需重启。
* 三个内置预设：`jp_vtuber_game`（日语 VTuber）、`fps_en`（英语 FPS）、`default_gaming`（英日混说）。

---

## 五、常见问题排查

### 1. 识别不出声 / 明显变慢 → 确认走的是 NVIDIA 独显

`speech.cpp` 的 `auto` 设备可能落到 AMD 780M 核显上。配置里固定：

```yaml
asr:
  device: "Vulkan1"
```

启动时会自动执行 `speech devices` 校验：设备不是 NVIDIA GPU 时会告警并自动改用 NVIDIA 设备，
状态里可通过 `device_used` / `device_warning` 查看。手动确认：

```powershell
vendor\speech.cpp\v0.15.0\speech.exe devices
```

### 2. 延迟忽高忽低 → 检查系统代理

所有本地请求（8081 / 8082）都使用 `httpx.AsyncClient(trust_env=False)` 复用连接，**不经过系统代理**。
如果你自己在终端里用 `curl` 调试，记得加 `--noproxy '*'`，否则会被 `HTTP_PROXY=127.0.0.1:10809` 劫持。

### 3. 手机打不开页面

* 确认手机和电脑在同一 Wi-Fi；
* 放行防火墙 8000 端口（见上文一条命令）；
* 弹窗里换另一个 IPv4（虚拟网卡 / Tailscale 地址也可以试）；
* 探测失败时可用 `LIVESUB_LAN_IP=192.168.x.x` 手动指定。

### 4. 切换识别模型要等很久

模型热切换需要重新加载权重并编译 Vulkan 着色器，冷启动约 18–26 秒，缓存命中后约 3 秒。
切换期间悬浮窗和手机端都会显示「模型切换中（约 20 秒）…」，此时重复点击会被忽略（接口返回 409）。

### 5. 退出后还有残留进程

引擎子进程已挂到 Windows Job Object 上：主程序无论正常退出还是被强制结束，
`speech.exe` / `llama-server.exe` 都会被系统一并回收，显存随之释放。

### 6. 字幕在静音时刷屏

不会。本地双轨 VAD（250–3500 Hz 带通 + CPU Silero）只负责判断语音边界，纯静音不会产生任何分段，
识别结果还会再过一层重复/幻觉过滤。

---

## 六、目录结构

```
app/                    Python 主程序（PC 端全部源码）
  audio/                capture.py（WASAPI 内录）  vad.py（双轨抗噪 VAD）
  core/                 config.py  paths.py（开发/打包双根路径）  desktop.py（无控制台流重定向 + 单实例锁）
                        process_manager.py（引擎生命周期 + 热切换）  pipeline.py
  services/             asr_service.py  mt_service.py（Hy-MT3 提示词与优先级调度）
  server/               api.py（FastAPI 网关）  static/（Web PWA：三页界面 + sw.js）
  ui/                   overlay.py（HUD 极简字幕框 + ⚙ 设置浮层）  tray.py  qr_dialog.py  hotkeys.py  settings.py  bridge.py  preset_dialog.py
assets/                 app_icon.ico（应用图标）
presets/                术语预设（YAML，可自行扩展；支持 glossary[].aliases 错听归一化）
scripts/                构建与验收脚本（build_desktop / release_acceptance / ui_selftest / streaming_latency 等）
tests/                  PC pytest 回归 + web_smoke.mjs 前端冒烟；assets/ 测试音频（不进版本库）
docs/                   审计与修复报告（audit-report / fix-report / uiux-report）
vendor/                 speech.cpp 与 llama.cpp 可执行文件（不进版本库）
dist/                   打包产物：LiveSub-Hub/（桌面端）（不进版本库）
logs/                   运行日志；archive/ 存放历史调试与 QA 截图（不进版本库）
config.yaml             实际配置（不进版本库；模板见 config.example.yaml）
ui_state.json           HUD 窗口偏好（自动生成，不进版本库）
build/  *.egg-info/     PyInstaller / pip 可再生中间产物（可随时删除，不进版本库）
```

维护提示：
* `build/`、`livesub_hub.egg-info/`、`.pytest_cache/` 均为可再生目录，磁盘紧张时可直接删除，下次打包/安装自动重建。
* 历史调试日志与 QA 截图统一归档在 `logs/archive/`，`logs/` 根部只保留引擎运行日志与最近一轮验收证据。
* 三份质量报告在 `docs/`（根目录同名文件为会话留存的原件，内容一致）。

---

## 七、打包成独立桌面软件（零黑框）

```powershell
# 1. 生成图标（assets/app_icon.ico + PWA 图标）
.venv\Scripts\python.exe scripts\make_icons.py

# 2. PyInstaller 打包到 dist\LiveSub-Hub\LiveSub-Hub.exe（--onedir --windowed --noconsole）
.venv\Scripts\python.exe scripts\build_desktop.py

# 3. 在桌面创建快捷方式（wscript 实现，全程无控制台窗口）
.venv\Scripts\python.exe scripts\create_shortcut.py
```

打包要点：

* `vendor/`、`presets/`、`config.yaml`、`logs/` 保留在 exe 同级目录，方便编辑；`vendor/` 以硬链接同步，不重复占用磁盘。
* 静态资源（Web 界面、Silero VAD 模型、图标）打包进 exe 内部，兼容 `_MEIPASS`。
* `--windowed` 模式下 `sys.stdout/stderr` 为 `None`，已自动重定向到 `logs/app.log`；uvicorn 使用 `log_config=None` 避免调用 `isatty()` 崩溃。
* 所有子进程（`speech.exe`、`llama-server.exe`、`taskkill`、`ipconfig`）均带 `CREATE_NO_WINDOW`，彻底无黑框。
* 命名互斥锁防双开：重复双击 exe 只会弹出提示，不会重复拉起引擎。
* 退出（托盘 → 退出程序，或关窗口）后 Windows Job Object 保证引擎进程、端口与显存 100% 清零。

---

## 八、启动参数

```powershell
.venv\Scripts\python.exe -m app.main --help
```

| 参数 | 说明 |
| --- | --- |
| （无） | 完整桌面模式 |
| `--headless` | 网关 + 引擎 + 内录，无 GUI |
| `--cli` | 终端调试模式 |
| `--no-audio` | 只跑网关，不抓音频 |
| `--audio-file <wav>` | 用音频文件替代系统内录（调试双轨 VAD 用） |
| `--mode <ja/en/ja_cohere/mixed>` | 覆盖初始识别模型 |
| `--preset <name>` | 覆盖初始术语预设 |
| `--host` / `--port` | 覆盖网关监听地址与端口 |

---

## 九、Android 客户端（已废弃）

Android 原生客户端已于 2026-12-13 废弃移除，不再开发手机版。手机访问请使用 Web PWA（扫码打开局域网页面即可，功能见第二节）。
