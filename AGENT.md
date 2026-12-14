# AGENT.md — 低 token 作业手册

规则：先查 §2 任务卡直达锚点，只读列出的符号，勿通读文件；只跑卡内指定测试；全绿即交付。**改源码后必须重打包 exe 才算交付**（运行中的 dist 不会自动生效）。深度背景才看 README.md / docs/*report*.md。基线 2026-12-13 全绿（pytest 68 / UI 自检 44 / Web 冒烟 / frozen 验收 18）。

**Android 原生客户端已废弃删除（2026-12-13）**：不再开发手机版。`/download/apk` 路由、`apk_available` 字段、Web APK 下载条、build_android.py 均已移除。残留 `android/` 目录与 dist APK 文件受会话保护删不掉，属死文件，勿引用勿修复。手机访问走 Web PWA（保留）。

## 1. 系统速览（30 秒）

本地离线直播字幕：WASAPI内录→Silero VAD切句→speech.cpp ASR(:8081,Vulkan)→ASR后aliases归一化→Hy-MT3翻译(llama-server :8082,CUDA,ctx4096)→FastAPI WS(:8000)→两端(PySide6 HUD / 原生JS PWA，手机浏览器也用 PWA)。
关键文件：`app/core/pipeline.py`(调度) `app/audio/vad.py`(切句) `app/services/{asr,mt}_service.py`(引擎客户端+aliases) `app/server/api.py`(网关) `app/ui/overlay.py`(HUD) `app/ui/preset_dialog.py`(术语编辑器) `app/core/process_manager.py`(引擎生命周期)。
运行：`start.bat`；环境：uv 管理 venv（无 pip，装包 `uv pip install --python .venv/Scripts/python.exe`）。
预设库（presets/，5 份）：wuwa_en/wuwa_jp(鸣潮)、general_en/general_jp(通用)、fps_en。glossary 条目支持可选 `aliases: list[str]`（错听别名→source 归一化）。日语读音已按日服官方核对（吟霖=いんりん、漂泊者=ひょうはくしゃ、守岸人=ショアキーパー、唤取日服写作集音）。

## 2. 任务卡（优化方向 → 精确落点 → 最小验证）

### T1 同模型档位秒切（性价比最高）
现状：en/ja_cohere/mixed 用同一 Cohere 模型，但切档仍杀进程重载(~20s)。
落点：`process_manager.py:request_switch`——若新旧 mode 的 `config.asr_mode(m)["model"]` 相同且 READY，直接改 `self.asr_mode`+发 status，跳过 `_do_switch`。注意 `api.py:_after_switch` 会调 `pipeline.sync_preset_with_mode/sync_streaming_interval`，秒切路径也要触发。
验证：`pytest tests/test_api_ws.py -q` + 手测 en→mixed 应 <1s；改状态机需补一条单测。

### T2 草稿译文闪烁
落点：`pipeline.py:_maybe_draft_translate`(节流0.45s/增长≥2字符) 与前端 `app/server/static/app.js:fillPartialTranslation`。后端可调 `config.yaml streaming.draft_mt_*`；前端只做淡化过渡，禁改 HTML/CSS 结构。
验证：`pytest tests/test_streaming.py -q` + `node tests/web_smoke.mjs`。

### T3 VAD 切点质量
落点：`vad.py:_force_cut`(L191，RMS谷值) 与 `_maybe_partial`(L172)。Segment(id,rev,is_final,pcm) 契约不可变；**强切尾段必须分配新 utterance_id**（`_new_utterance` L213）——复用旧 id 会被 HUD 定稿 rev 锁拒绝一切尾段草稿（曾致"满两行后流式失效"，有回归锁定）。
验证：`pytest tests/test_streaming.py -q` + `python scripts/streaming_latency.py`（基线：首草稿~0.3s/译文~0.4s/定稿3.7s，不得劣化）。

### T4 P2 遗留小修
- VAD模型缺失裸异常：`app/core/paths.py:vad_model_path` 兜底返回不存在路径→抛带文案 FileNotFoundError
- FileCapture 仅PCM16/尾帧丢：`app/audio/capture.py:FileCapture._run`
- dist config 绝对路径：`config.yaml` 三处 D:/work/...（换机部署问题）
验证：`pytest tests/test_audio_capture.py -q`。

### T5 git 基线（建议第一步）
项目无版本控制。`git init && git add -A && git commit`（.gitignore 已排除 keystore/config.yaml/模型/dist；android/ 死目录可一并排除或删除）。

### T6 上传与直播抢 ASR 锁
落点：`asr_service.py` `Semaphore(1)` 直播/上传共用；上传已有120s超时(`api.py UPLOAD_TRANSCRIBE_TIMEOUT`)。可分设信号量。
验证：`pytest tests/test_api_ws.py -q`。

### T7 扩充 aliases / 读音词表
落点：presets/*.yaml 的 glossary[].aliases（仅≥5字母高辨识度专名，禁给常见短词加）与 asr_keywords（写法必须=同文件 glossary.source；读音须官方核对，禁脑补；删1-2假名高危撞车词）。
验证：`pytest tests/test_glossary_integration.py -q` + 写法对齐脚本（见 §5）。

## 3. 硬约束（违反=返工，均有测试锁定）

1. 两端事件字段对齐：id=int(Web number)；改协议同步更新 web_smoke
2. 本机引擎 httpx 一律 `trust_env=False`
3. Haas 才传 keywords[]，Cohere 严禁；Cohere 显式 language，auto 仅 mixed。**keywords[] 值必须是单个逗号分隔字符串**（`asr_service.py:_build_fields`）——httpx 列表编码的重复字段被 speech.cpp 静默忽略（黑盒实测）；多读音展开为 写法=读音1,写法=读音2
4. Hy-MT3 提示词：单 user 无 system（`mt_service.build_prompt`）
5. 草稿 MT `record=False` 永不写历史；recent 回放只存定稿
6. 子进程全 CREATE_NO_WINDOW；JobObject+atexit+taskkill 三层回收不得删
7. frozen 双根：可写走 APP_ROOT(exe旁)，只读走 RESOURCE_ROOT(_MEIPASS)——`paths.py`
8. HUD：无常驻小字(仅加载期"加载中...")；三层防收回(`overlay.py:is_interacting`/leave 350ms防抖/`_Combo.hidePopup`)；禁低级键盘钩子(反作弊)
9. HUD 高度自适应(`overlay.py:_fit_height` L1275 + `canvas.content_height`)：底边锚定、空窗48px、手动拖拽中不抢——改排版必须同步 content_height 计算。**手动拉伸**：右缘拉宽/下缘拉高/右下角双拉（`_edge_mode` L1213，边缘9px）；纵向拉伸持久化为 `min_height` 下限（`mouseReleaseEvent` L1260），自适应只在下限之上收缩；拉回旧下限以下=恢复全自动；托盘重置清零 min_height。拉伸期间 `_fit_height` 绝不抢（_resize_mode 守卫）
10. PriorityGate 取消必须归还额度(`mt_service.py` PriorityGate，曾致全量死锁)
11. 退出：graceful=2s+kill线程锁+`_child_env()`环境块限幅(32767上限)+**capture.stop 先关流再 join**(`capture.py:LoopbackCapture.stop`，否则退出拖到5.3s 超验收线)——不得回退
12. 预设删除保护：`config.py:delete` 至少保留一个预设+安全名校验；编辑器整行选择/Delete键/删除预设二次确认不得回退
13. aliases 归一化(`mt_service.py:apply_glossary_aliases`)：ASCII 词边界不分大小写/CJK 子串/最长优先；接入点在 clean_text/repetition 之后、上屏与翻译之前（pipeline 草稿定稿同路径 + api 上传路径）；`config.py` reload 补默认[]/save 保留；编辑器 `_aliases_map` 不丢字段——旧 YAML 无 aliases 必须兼容
14. asr_keywords 等号左边写法必须存在于同文件 glossary[].source；llama `-c` 下限 4096（`process_manager.py`，每槽≥2048）
15. **不得重新引入 Android/APK 链路**：/download/apk、apk_available、build_android 已删；docs/ 历史报告中的 Android 章节仅供追溯
16. VAD 强切尾段必须新 utterance_id（`vad.py:_new_utterance`）；HUD 定稿行 rev 锁(1<<30)与草稿防乱序不得回退——两者交互曾致长语音流式失效

## 4. 验证命令（按改动范围选最小集）

| 改动 | 命令 |
|---|---|
| Python 后端 | `.venv\Scripts\python.exe -m pytest tests/ -q`（68项，~6s） |
| 术语/aliases/keywords | `pytest tests/test_glossary_integration.py -q`（12项） |
| Web app.js | `node tests/web_smoke.mjs` |
| HUD/Qt/术语编辑器/拉伸 | `.venv\Scripts\python.exe scripts/ui_selftest.py`（44项，含6项拉伸用例；**先关运行中实例**否则热键2项必FAIL） |
| 流式/VAD | 上 + `python scripts/streaming_latency.py`（真实引擎） |
| **任何 PC 源码改动交付前** | `python scripts/build_desktop.py` 重打包 + `python scripts/release_acceptance.py`（18项：启动/鉴权/WS/活跃WS优雅退出≤3s/零残留）；presets 硬链接自动同步，cmp 校验即可 |

## 5. 陷阱速查

- **改源码≠生效**：用户跑的是 dist exe，必须重打包；曾因此"看不到删除按钮"返工
- **keywords[] 列表形式无效**：speech.cpp 只认单逗号字符串；`keywords` 裸字段直接 400。热词是 steers 引导非硬替换，alpha 默认 2 即可，调大+guard=false 会复读
- ui_selftest 热键 2 项 FAIL 通常=运行中实例占用 Ctrl+Alt+T/P/H，先关实例再跑
- bash 大环境变量→`_child_env` 自动丢弃并 warning，属正常防护；llama-server 秒退 0xC0000374=环境块超限，非代码 bug
- 退出>3s 先查 capture.stop 是否先关流（阻塞 read 会拖满 join 超时）
- **"满两行后流式失效/整句突弹"**：先查强切尾段 id 是否复用（vad._force_cut 必须调 _new_utterance）；短句复现不出来，要用 ≥15s 连续语音触发 6s 强切
- Windows WDDM 下 nvidia-smi 不显示单进程显存；资源基线：RAM≈2.1GB、显存≈3.3-3.9GB、空闲CPU≈2.4%整机
- 测试 WAV 在 tests/assets/（不进版本库）；venv 无 pip；打包 vendor/presets 用硬链接（改源即同步 dist，勿再 cp 同文件报错）
- 写法对齐校验：`PresetManager().get(n)` 后检查每条 asr_keywords.split('=')[0] ∈ glossary sources
- `android/`、`dist/android/`、`dist/LiveSub-Hub/android/` 为受保护死文件（会话删除限制），代码已零引用，勿试图修复或重新接入
- 三份聊天交付报告原件受会话保护删不掉，以 docs/ 副本为准