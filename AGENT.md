# AGENT.md — 声映 Sona 开发与协作手册

规则：先定位锚点、最小化阅读范围、按改动面跑对应测试；全绿即交付。深度历史背景见 `docs/*report*.md`。

> **重要变更（2026-12-14 开源版）**：
> - 品牌名统一为 **声映 Sona**（底层 API、配置键与 `livesub_*` 本地存储键保持兼容）。
> - **已取消 PyInstaller `.exe` 打包链路**（移除 `build_desktop.py` / `.spec` / `dist` / `build` / `sys.frozen` 分支），统一改为源码 `.venv` + `install.bat` / `install.ps1` + `start.bat` 分发。
> - **外部模型与引擎全部收拢为项目内相对路径**：`models/speech.cpp`、`models/Hy-MT3-1.8B-Q8_0.gguf`、`models/silero_vad.onnx`、`vendor/speech.cpp/v0.15.0/speech.exe`、`vendor/llama.cpp/b13101/llama-server.exe`。
> - **识别模式精简为三档：`jp` / `en` / `mix`**（移除 `ja_cohere` 及旧 `ja`/`mixed` 键名）。
> - Android 原生客户端已彻底废弃，`android/` 为历史忽略目录，严禁重新引入。

## 1. 系统速览

本地离线实时双语字幕：WASAPI 非阻塞回调内录 (`capture.py`) → Silero VAD 切句 (`vad.py`) → `speech.cpp` ASR (`:8081`, Vulkan) → ASR 后 `aliases` 归一化 (`glossary.py` / `mt_service.py`) → `Hy-MT3-1.8B` 翻译 (`llama-server :8082`, CUDA, ctx≥4096) → FastAPI + WebSocket (`:8000`) → 桌面 PySide6 浮窗 (`overlay.py`) / Web PWA (`app/server/static/`)。

关键路径：
- 安装与启动：`installer/SonaInstaller.cs` + `scripts/build_installer.py`（产出 ~100 KB 原生 WPF 图形安装向导 `install.exe`）、`install.bat`、`install.ps1`、`start.bat`、`start_headless.bat`
- 路径与配置：`app/core/paths.py`（全部相对 `PROJECT_ROOT`）、`app/core/config.py`、`config.example.yaml`
- 核心流水线：`app/core/pipeline.py`、`app/core/process_manager.py`、`app/core/glossary.py`、`app/core/metrics.py`
- 引擎客户端：`app/services/asr_service.py`、`app/services/mt_service.py`
- 服务端与 Web：`app/server/api.py`、`app/server/static/{index.html,style.css,app.js,sw.js,manifest.webmanifest}`
- 桌面端 UI：`app/ui/{theme.py,overlay.py,preset_dialog.py,qr_dialog.py,tray.py,bridge.py,hotkeys.py}`

## 2. 不可违背的工程红线（均有测试锁定）

1. **三档模式契约（`jp` / `en` / `mix`）**：
   - `jp`：`Haas-ja-v1.0-dialogue`，`language="ja"`，`use_keywords=True`，`transcript_mode=""`（Haas 不接受 `transcript_mode`）。
   - `en`：`cohere-transcribe-2.0:q4_k`，显式 `language="en"`，`use_keywords=False`，`transcript_mode="clean"`。
   - `mix`：`cohere-transcribe-2.0:q4_k`，`language="auto"`（**`auto` 仅用于 `mix`**），`use_keywords=False`，`transcript_mode="clean"`。
   - **Haas 才传 `keywords[]`，Cohere 严禁传**；且 `keywords[]` 必须是单个逗号分隔字符串（`asr_service.py:_build_fields`），不可为列表。
   - 同模型切档（`en ↔ mix`）走无感秒切，不杀 `speech.exe`。
2. **Hy-MT3 提示词**：严禁发送 `system` role，仅单 `user` 消息（`mt_service.build_prompt`）；llama `-c` 下限 4096。
3. **本机请求与子进程**：本机引擎 httpx 一律 `trust_env=False`；子进程全 `CREATE_NO_WINDOW`；`JobObject` + `atexit` + `taskkill` 三层回收不得删除；`_child_env()` 环境块 32767 限幅不得删除；`SPEECH_MODEL_DIR` 必须先 `resolve_path` 转绝对路径再注入子进程环境。
4. **音频与退出性能**：`LoopbackCapture` 使用 PortAudio 非阻塞 `stream_callback` 模式，退出链并行回收 server / capture / JobObject（带活跃 WS 优雅退出 <1.5s，验收红线 ≤3.5s）。
5. **流式防乱序与延迟**：草稿 MT `record=False` 永不写历史；VAD 强切尾段必须分配新 `utterance_id`（`vad.py:_new_utterance`）；HUD 定稿行 rev 锁 (`1<<30`) 不得回退；流式基线首草稿 ~300ms / 首草稿译文 ~400ms 不得劣化。
6. **并发安全**：`PriorityGate` 取消必须归还额度（`mt_service.py`）；`asr_service.py` 保持 `_sem` 与直播优先 `_gate`。
7. **前端样式与行为红线**：
   - Web `style.css` 严禁出现 `gradient(` 或 `box-shadow`（含注释）；`index.html` 严禁 emoji；`app.js` 严禁 `setInterval(` / 原生 `prompt(` / `alert(`；所有 `el.*` 必须与 `index.html` 的 `id` 一一对应。
   - `sw.js` 严禁拦截 `/ws/`、`/api/`、`/v1/`、`/download/` 或带 `?token=` 的请求。
   - HUD 静止态零动画轮询（0% 闲置 CPU），无常驻小字（仅加载/切换期显示 `准备中…`），三层悬停防收回与手动拉伸 `_fit_height` 同步契约不得回退。
8. **开源洁癖红线**：绝不将 `models/` 大权重、`vendor/` 二进制、`config.yaml`、`.env`、`logs/` 或内部工具目录纳入 Git 追踪；禁止在源码或示例配置中硬编码本机绝对路径。

## 3. 验证命令

| 改动面 | 命令 |
| :--- | :--- |
| Python 单元与集成测试 | `.venv\Scripts\python.exe -m pytest tests/ -q` |
| Web 前端与 SW 冒烟 | `node tests/web_smoke.mjs` |
| 桌面 UI / 交互 / 图标自检 | `.venv\Scripts\python.exe scripts/ui_selftest.py`（先关闭运行中实例） |
| 真实引擎流式延迟基准 | `.venv\Scripts\python.exe scripts/streaming_latency.py` |
| 18 项端到端运行验收 | `.venv\Scripts\python.exe scripts/release_acceptance.py` |
| 安装脚本自检 | `powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1 -CheckOnly` |
