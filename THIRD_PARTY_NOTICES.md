# Third-Party Notices & Model Licenses

**声映 Sona** 本身的代码与安装器基于 **MIT License** 开源（见根目录 `LICENSE`）。本仓库与 GitHub Release **不包含**任何第三方模型权重与预编译推理引擎二进制；安装器仅在用户本地环境运行时从各上游官方源按其原始开源协议自动拉取对应组件。

---

## 1. 本地模型权重（Model Weights）

| 模型名称 | 用途 | 上游作者 / 仓库 | 开源协议 |
| :--- | :--- | :--- | :--- |
| **Haas-ja-v1.0-dialogue** | 日语对话语音识别（`jp` 模式） | [dena-ai/Haas-ja-v1.0-dialogue](https://huggingface.co/dena-ai/Haas-ja-v1.0-dialogue) / GGUF：[sakasegawa/Haas-ja-v1.0-dialogue-GGUF](https://huggingface.co/sakasegawa/Haas-ja-v1.0-dialogue-GGUF) | **Apache License 2.0** |
| **Cohere Transcribe 2.0** | 英语 / 多语混说识别（`en` / `mix` 模式） | [CohereLabs/cohere-transcribe-2.0](https://huggingface.co/CohereLabs/cohere-transcribe-2.0) / GGUF：[sakasegawa/cohere-transcribe-2.0-GGUF](https://huggingface.co/sakasegawa/cohere-transcribe-2.0-GGUF) | **Apache License 2.0** |
| **Hy-MT3-1.8B** | 本地实时双语翻译（`Hy-MT3-1.8B-Q8_0.gguf`） | [tencent/Hy-MT3-1.8B](https://huggingface.co/tencent/Hy-MT3-1.8B) / GGUF：[tencent/Hy-MT3-1.8B-GGUF](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) | **Apache License 2.0** |
| **Silero VAD** | 实时语音活动检测与切句（`silero_vad.onnx`） | [snakers4/silero-vad](https://github.com/snakers4/silero-vad) | **MIT License** |

---

## 2. 推理引擎与运行时（Inference Engines & Runtime）

| 组件 | 用途 | 上游仓库 | 开源协议 |
| :--- | :--- | :--- | :--- |
| **speech.cpp** (`v0.15.0`) | 本地 Vulkan ASR 推理服务 | [nyosegawa/speech.cpp](https://github.com/nyosegawa/speech.cpp) | **MIT License** |
| **llama.cpp** (`b13101`) | 本地 CUDA / Vulkan LLM 翻译服务 | [ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp) | **MIT License** |

> 关于 CUDA 运行时 DLL：若用户机器存在 NVIDIA GPU，安装脚本会直接引导从 `ggml-org/llama.cpp` 官方 Release 获取对应运行时包，本仓库与本项目的 GitHub Release 均不二次打包或分发任何专有 CUDA 库。

---

## 3. 主要 Python 开源依赖

桌面端与服务端依赖均通过 `uv` / `pip` 在用户本地 `.venv` 虚拟环境中从 PyPI 动态安装（未使用静态编译打包），包括但不限于：

- **PySide6** (`>=6.6`) — **LGPL-3.0**（[Qt for Python](https://wiki.qt.io/Qt_for_Python)）
- **FastAPI / Uvicorn** — **MIT / BSD-3-Clause**
- **ONNX Runtime** — **MIT**
- **PyAudioWPatch** — **MIT**
- **NumPy / SciPy / httpx / PyYAML / qrcode** — **BSD / MIT / Apache-2.0**

---

## 4. 社区术语预设声明（Presets Disclaimer）

`presets/` 目录中内置的游戏/直播场景术语对照表（如 `wuwa_jp.yaml`、`wuwa_en.yaml`、`fps_en.yaml`、`general_*.yaml`）仅为社区整理的中外文公开专有名词与常见听写纠错文本映射，不含任何游戏本体美术、音频、代码或受版权保护的数据资产，与对应游戏开发商/发行商无官方关联或背书。
