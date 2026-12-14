# 声映 Sona

> **声起字映，100% 本地离线的实时双语字幕工具（桌面浮窗 + 手机/平板副屏 PWA）**

无需云端 API、无需订阅费，直接捕获 Windows 系统声音（直播、游戏、视频、会议），在本地消费级显卡上以 **~300 ms 首草稿延迟** 完成实时语音听写与双语翻译，并以极简通透的字幕浮窗呈现在桌面或局域网任意副屏设备上。

---

## 界面预览

> 截图占位：桌面影院级双语字幕浮窗 / 控制中心 / 手机副屏 PWA（影院沉浸模式）
>
> `docs/screenshots/desktop-hud.png` · `docs/screenshots/web-pwa.png`

---

## 核心特性

- **极低延迟流式听译**：Silero VAD 双轨切句 + `speech.cpp`（Vulkan）+ `Hy-MT3-1.8B`（CUDA），说话中约 300ms 出现草稿预览、400ms 同步草稿译文，停顿后平滑落定。
- **三档精简语言模式（`jp` / `en` / `mix`）**：日语对话由 `Haas-ja` 负责（支持日语读音词表），英语与多语混说由 `Cohere Transcribe 2.0` 负责，`en ↔ mix` 同模型无感秒切。
- **苹果级极简桌面浮窗（PySide6）**：
  - 闲置态 100% 隐形，无边框、双层描边抗高亮背景；悬停浮现 Dynamic Island 快捷胶囊，右键任意位置就地呼出控制中心。
  - **直接操控**：`Ctrl + 滚轮` 直调字号、`Shift + 滚轮` 直调背景透度、双击复制当前句、拖动自动磁吸屏幕中轴与安全边距。
  - **锁定浮窗（点击穿透）**：玩游戏 / 看直播不抢鼠标焦点，支持全局快捷键随时呼回。
- **零门槛词库与纠错**：
  - 桌面端与 Web 端均支持「点词成词」（轻点当前字幕词块自动填入原文或听错词）、多步撤销删行与热重载，保存后下一句立即生效。
- **局域网副屏 Web PWA**：扫码即连手机/平板/副屏浏览器，支持影院沉浸模式、屏幕常亮、5 秒清屏撤销、文本翻译台与音频导入识别。

---

## 硬件与系统要求

| 项目 | 最低 / 推荐要求 |
| :--- | :--- |
| 操作系统 | Windows 10 / 11（64 位，用于 WASAPI 系统内录） |
| 显卡 | NVIDIA 独显，**8 GB 及以上显存**（支持 CUDA + Vulkan） |
| 内存 | 16 GB 及以上 |
| 运行环境 | Python 3.10+ 或 [uv](https://docs.astral.sh/uv/)（由安装脚本自动创建独立 `.venv`） |

> 典型资源占用：显存约 3.3–3.9 GB，内存约 2.1 GB，桌面浮窗静止态 CPU 占用接近 0%。

---

## 目录结构

```text
.
├── install.exe              # 现代化图形安装向导（由 scripts/build_installer.py 生成，~100 KB）
├── install.bat              # 命令行一键安装入口（底层调用 install.ps1）
├── install.ps1              # PowerShell 安装向导（支持 -CheckOnly / -SkipDownload）
├── start.bat                # 启动桌面字幕浮窗（无黑框窗口）
├── start_headless.bat       # 纯后台模式（仅引擎 + Web 副屏服务）
├── installer/               # 图形安装向导原生 WPF 源码（SonaInstaller.cs）
├── config.example.yaml      # 配置模板（安装时自动生成本地 config.yaml）
├── presets/                 # 场景词库（YAML，可随界面热编辑）
├── models/                  # 本地模型权重目录（不进 Git）
│   ├── silero_vad.onnx
│   ├── Hy-MT3-1.8B-Q8_0.gguf
│   └── speech.cpp/          # Haas-ja 与 Cohere 2.0 GGUF
├── vendor/                  # 本地推理引擎目录（不进 Git）
│   ├── speech.cpp/v0.15.0/speech.exe
│   └── llama.cpp/b13101/llama-server.exe
├── assets/                  # 应用图标（app_icon.ico）
├── app/                     # 核心源码（audio / core / services / server / ui）
├── scripts/                 # 自检、延迟基准、桌面快捷方式等工具脚本
└── tests/                   # pytest 单元测试与 Web 冒烟测试
```

---

## 快速开始（一键安装）

### 1. 克隆仓库并运行图形安装向导

```powershell
git clone <你的仓库地址> sona
cd sona
# 1 秒构建原生图形安装向导 install.exe（仅使用 Windows 内置 .NET，无需额外 SDK）
python scripts/build_installer.py
```

双击运行 **`install.exe`**（或从 Releases 下载，亦可直接双击命令行版 **`install.bat`**），图形向导将分 4 步引导完成：
1. 欢迎页即时概览运行环境与核心组件状态；
2. 确认安装目录、查看 6 项引擎与模型体检结果并勾选安装选项；
3. 实时进度条自动配置 `.venv`、安装依赖、初始化 `config.yaml`（不覆盖已有配置）并尝试补齐模型；
4. 完成后一键创建桌面快捷方式并直接启动「声映 Sona」（若有大型权重因网络受限待手动放入，向导会列出对应路径并支持随时「重新检测」）。

> 常用参数：
> - `.\install.ps1 -CheckOnly`：仅体检环境与模型是否就绪，不修改任何文件。
> - `.\install.ps1 -SkipDownload`：仅配置 Python 环境与 `config.yaml`，模型稍后手动放入。

### 2. 模型与引擎放置清单

若选择手动准备，将文件放到项目内对应相对路径即可（换盘符或换电脑无需修改任何绝对路径）：

| 资产 | 放置路径 | 说明 |
| :--- | :--- | :--- |
| Silero VAD (~2 MB) | `models/silero_vad.onnx` | 实时语音活动检测与切句 |
| Hy-MT3 翻译模型 (~1.9 GB) | `models/Hy-MT3-1.8B-Q8_0.gguf` | 本地双语翻译大模型 |
| speech.cpp 引擎 | `vendor/speech.cpp/v0.15.0/speech.exe` | Vulkan 语音识别引擎（Windows x64） |
| Haas 日语模型 (~650 MB) | `models/speech.cpp/`（用 `speech.exe pull haas-ja-v1.0-dialogue`） | `jp` 模式专用 |
| Cohere 2.0 模型 (~1.2 GB) | `models/speech.cpp/`（用 `speech.exe pull cohere-transcribe-2.0:q4_k`） | `en` / `mix` 模式共用 |
| llama.cpp 引擎 | `vendor/llama.cpp/b13101/llama-server.exe` | CUDA 翻译推理引擎（含对应 CUDA DLL） |

### 3. 启动使用

- **桌面字幕浮窗（推荐）**：双击 `start.bat`
- **纯后台 + 副屏模式**：双击 `start_headless.bat`
- **创建桌面快捷方式（可选）**：`.venv\Scripts\python.exe scripts\create_shortcut.py`

---

## 三档听译模式说明

| 模式键 | 显示名称 | 底层识别模型 | 适用场景与特点 |
| :---: | :---: | :--- | :--- |
| **`jp`** | 日语 | `Haas-ja-v1.0-dialogue` | 日语直播、VTuber、日配游戏；支持日语读音词表引导专名 |
| **`en`** | 英语 | `Cohere Transcribe 2.0` | 纯英语游戏语音、解说、视频；显式英文识别，支持听错词纠错 |
| **`mix`** | 混说 | `Cohere Transcribe 2.0` | 多语穿插或语种不固定场景；与 `en` 共用显存模型，切换**无需重启、秒切生效** |

命令行也可直接覆盖初始模式，例如：`.venv\Scripts\python.exe -m app.main --mode en`。

---

## 常用快捷键

- **桌面全局快捷键**：`Ctrl+Alt+T` 锁定/解锁浮窗（点击穿透） · `Ctrl+Alt+P` 暂停/继续识别 · `Ctrl+Alt+H` 显示/隐藏浮窗
- **桌面浮窗直接操控**：`Ctrl+滚轮` 调字号 · `Shift+滚轮` 调背景透度 · `双击` 复制当前句 · `右键` 打开控制中心
- **Web 副屏快捷键**：`Space` 暂停/继续 · `F` 影院沉浸模式 · `+`/`-` 调字号 · `C` 复制最新句 · `1`/`2`/`3` 切换标签页 · `Esc` 退出弹窗或沉浸

---

## 常见问题

**Q：启动提示未找到 NVIDIA Vulkan 设备，或者字幕识别特别慢？**  
A：确认已安装最新 NVIDIA 显卡驱动。声映启动时会自动扫描 `speech devices` 并优先绑定 NVIDIA 独显；如有多张显卡，可在 `config.yaml` 中调整 `asr.device`。

**Q：如何给手机/平板副屏开启访问口令？**  
A：在 `config.yaml` 的 `server.auth_token`（或 `.env` 的 `LIVESUB_AUTH_TOKEN`）中填入任意口令，重启后在桌面控制中心点击「连接副屏」扫码，口令会自动安全写入副屏本地并从地址栏抹除。

**Q：专有名词或人名老是听错/翻错怎么办？**  
A：悬停桌面浮窗点击 `+`（或在 Web 端轻点字幕行选择 `+词条`），点选原句词块即可填入「原文里怎么写」与「想翻译成什么」；若识别拼错，展开下方「听不准时再填」填入容易听错的拼法或日语假名读音，保存后下一句立即生效。

---

## 开发与自动化测试

```powershell
# 后端单元测试
.venv\Scripts\python.exe -m pytest tests/ -q

# Web 前端与 Service Worker 冒烟测试
node tests/web_smoke.mjs

# 桌面 HUD / 交互 / 托盘无头自检（请先关闭运行中的实例）
.venv\Scripts\python.exe scripts/ui_selftest.py

# 真实引擎流式延迟基准
.venv\Scripts\python.exe scripts/streaming_latency.py

# 端到端启动、鉴权与优雅退出验收（18 项）
.venv\Scripts\python.exe scripts/release_acceptance.py
```

---

## License

MIT
