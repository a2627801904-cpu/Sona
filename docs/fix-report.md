# LiveSub-Hub 缺陷修复与双端重构建验收报告

- 日期：2026-12-10
- 依据：`audit-report.md`（37 条缺陷，全部行号已逐一复核后动手）
- 范围：全部 4 个 P0 + 核心 P1（15 条中 14 条修复，P1-10 死代码删除）+ 高性价比 P2（12 条）
- 产物：`dist/android/LiveSub-Hub.apk`（5.6 MiB，v2 签名校验通过）、`dist/LiveSub-Hub/LiveSub-Hub.exe`（16.5 MiB，onedir 1780 MiB 含硬链接引擎）

---

## 一、修复清单（对照审计报告编号）

### P0（4/4 全部修复）

| 编号 | 修复内容 | 位置 | 回归证据 |
|---|---|---|---|
| P0-1 | `el` 表补 `btnApplyServer: $("btn-apply-server")`；全部 25 个 `el.*` 引用与 HTML id 程序化比对 100% 对齐 | app/server/static/app.js:31 | web_smoke.mjs：真实 app.js 在 DOM stub 中零异常执行，WS 建连、APK token 注入、按钮绑定全 PASS |
| P0-2 | `acquire()` 取消分支：`fut.done() and not fut.cancelled()` 时立即 `release()` 归还已授予额度 | app/services/mt_service.py:120-127 | test_priority_gate.py 5 项：limit=1/2 唤醒后取消不再死锁，50 轮压力额度守恒；**旧代码对照实验确认必死锁** |
| P0-3 | MainActivity 内容区 pad systemBars、BottomNav pad systemBars+ime；QuickTranslate 根布局 pad systemBars+ime | MainActivity.kt:27-42、QuickTranslateActivity.kt:60-68、activity_quick_translate.xml（quick_root） | compileDebugKotlin + assembleRelease 通过；真机 insets 行为需 Android 15 设备按清单复核 |
| P0-4 | `registerForActivityResult(RequestPermission())`：授权即自动开录；永久拒绝弹 AlertDialog 一键跳 `ACTION_APPLICATION_DETAILS_SETTINGS`；相机权限同样处理 | DeskFragment.kt:52-80、ConnectionFragment.kt:44-105 | Kotlin 编译通过；权限弹窗交互需真机复核 |

### P1（15/15 处理完毕）

| 编号 | 修复内容 | 位置 |
|---|---|---|
| P1-1 | WS 回放改 `for entry in list(ctx.pipeline.recent)` 快照 | app/server/api.py（ws_subtitles） |
| P1-2 | ERROR 态允许点当前模式重试：HUD `_mode_changed` 加 retry 分支 + 提示文案；Android chip 加 `retry = st.asrState == "error"`；Web 原本可重试 | overlay.py:748-758、SubtitlesFragment.kt（renderStatus） |
| P1-3 | 上传 25MB 上限：`file.size` 预检 + 1MB 分块读取累计超限 413；读取 30s 超时 408；推理 `wait_for` 120s 超时 504（取消即释放 ASR 信号量，直播立即恢复） | api.py `_read_upload_capped` / transcriptions 路由 |
| P1-4 | 前端读 token 存 localStorage 后 `history.replaceState` 擦除地址栏；announce 日志脱敏 `token=***`；sw.js 不缓存任何带 token 请求 | app.js:17-26、main.py announce、sw.js |
| P1-5 | Recorder 改 ByteArrayOutputStream 分块追加（无 O(n²) 扩容）；180s 硬上限自动停止并上传提示；OkHttp writeTimeout 60s / readTimeout 90s | Recorder.kt、WavEncoder.encodePcm16、LiveSubApp.kt:14-19 |
| P1-6 | `onPause()` 主动停录并释放 AudioRecord，已录部分转存后台 IO 协程上传；stop() 幂等 + join 读线程 | DeskFragment.kt onPause、Recorder.kt stop |
| P1-7 | QuickTranslate Manifest 补 `configChanges="orientation|screenSize|screenLayout|keyboardHidden|uiMode"`；ApiClient 全面改 enqueue + suspendCancellableCoroutine（invokeOnCancellation → call.cancel()）；浮窗关闭即取消在飞请求 | AndroidManifest.xml:39、ApiClient.kt:47-68、QuickTranslateActivity.kt |
| P1-8 | MainActivity 改 add/show/hide 复用三 Fragment；WS 提升为 Application 级单例（LiveSubApp.ws），Tab 切换/视图重建不断连不清屏；MainActivity configChanges 补 uiMode | MainActivity.kt:44-80、LiveSubApp.kt:27-31、SubtitlesFragment.kt |
| P1-9 | 按修复规格**保留**穿透+8s 淡出（游戏防遮挡）；取消穿透时立即 wake + 点亮定位框 8s；托盘 force_locate 原本已 wake；穿透 toast 增加托盘找回提示 | overlay.py set_click_through |
| P1-10 | `switch_asr_mode` 死代码删除，全工程无残留引用 | process_manager.py |
| P1-11 | stream:true 先 `ctx.mt.preflight()` 未就绪直接 503；流中上游异常补发 `data: {"error":...}` SSE 事件；非流式 RuntimeError 也映射 503 | api.py chat_completions、mt_service.preflight |
| P1-12 | 网关每进程 `session_id`（uuid 短码）随 /api/status 与 WS 握手下发；Web renderStatus 检测变化即 clearLines；Android 同样清列表 | api.py AppContext/full_status、app.js、Models.kt sessionId、SubtitlesFragment.kt |
| P1-13 | Hub.broadcast 改 `asyncio.gather` 并发 + 单客户端 `wait_for 2s`，超时/异常僵尸自动剔除 | api.py Hub._send_one/broadcast |
| P1-14 | 历史改 (url, token) JSON 成对存储（兼容旧纯 URL）；verify 用 baseOverride/tokenOverride 探测**成功后才 saveServer**；保存成功 `ws.restart()` + serverEpoch 通知全 UI 立即重连新地址 | Prefs.kt、ApiClient.kt:26-33、ConnectionFragment.kt verify、LiveSubApp.serverEpoch |
| P1-15 | uvicorn `timeout_graceful_shutdown=2`；`_Engine.kill` 加 threading.Lock 幂等；JobObject.close 加锁；force_quit 补 call_soon_threadsafe 唤醒 backend loop；shutdown 各 close 独立 try | main.py:52/296-308、process_manager.py |

### P2（12 条顺手修复）

P2-1 spawn 句柄 try/finally 显式 close；P2-4 `_pick_device`/`_open`/`_run` 三层异常捕获防设备风暴击穿线程；P2-5 ui_state.json 临时文件+os.replace 原子写；P2-6 401 单飞锁+单次重试上限；P2-7 sw.js 永不拦截 /api/、/v1/、/download/、带 token URL（缓存版本 v3→v4）；P2-8 presets 解析 opt+跳过坏元素；P2-9 扫码相机权限拒绝友好引导；P2-10 浮窗文本 2000 字符截断+NestedScrollView+maxLines=6；P2-11 ASCII 术语词边界匹配（buff 不再命中 buffer，CJK 保持子串）；P2-12 目标语言嗅探仅认显式指令行（正文"这篇文章…翻译成英文"不再劫持）；P2-13 keyboard 依赖移除（pyproject+venv）；P2-17 "设备"文案改用真实 device_used（Models 补字段）。

**未修复（低优先/部署文档类，维持审计建议）**：P2-2（VAD 缺失提示）、P2-3（FileCapture 尾帧）、P2-14（签名口令硬编码，自用可接受）、P2-15（dist 绝对路径，部署文档问题）、P2-16（announce QR 进日志）、P2-18 部分（latch 已加 20s 超时兜底 + tryEmit，已修）。

---

## 二、测试结果（全绿）

| 套件 | 结果 | 覆盖 |
|---|---|---|
| PC pytest（tests/，新增 6 文件） | **45 passed** | PriorityGate 竞态×5、术语词边界×9、嗅探防劫持×7、上传 413/408/504+信号量释放×4、SSE 503/错误事件×3、session_id×2、WS 快照竞态×2（含旧 bug 对照）、广播隔离×2、kill 幂等/原子写×6、重采样/设备风暴×5 |
| Web 冒烟（tests/web_smoke.mjs，Node vm 执行真实 app.js/sw.js） | **20 PASS** | 零 TypeError、el 映射完备、WS 初始化、APK token 注入、URL 擦除、session 重置、sw 缓存策略 6 URL 负例+1 正例 |
| Android testDebugUnitTest（新增 2 文件） | **24 passed, 0 failed** | 原有 Protocol/QrParser/WavEncoder 14 项 + PrefsHistory 成对存储×6 + RecorderBuffer/上限×4 |
| scripts/ui_selftest.py | **23/23** | HUD 渲染/状态机/穿透/热键/托盘/QR |
| 静态检查 | compileall / node --check 全过 | |

**测试有效性验证**：PriorityGate 测试用旧版代码对照运行确认"一次竞态即死锁"，新代码全绿——测试确实能抓住原 bug。

## 三、双端产物与真机就绪验收（scripts/release_acceptance.py，19/19 PASS）

- **APK**：`dist/android/LiveSub-Hub.apk` 5.6 MiB，`apksigner verify` v2 签名通过（SHA-256 b3281589…）；硬链接同步至 `dist/LiveSub-Hub/android/LiveSub-Hub.apk`，**MD5 一致：47c2c60100ea43805fadde6ba9e91989**。
- **EXE**：`dist/LiveSub-Hub/LiveSub-Hub.exe` 全新构建，_internal 含最新 static（btnApplyServer/session_id 已确认入包）与 silero_vad.onnx。
- **实测（frozen exe，真实引擎）**：
  - headless 启动至 ready，/api/status 带 session_id；WS 握手带 session_id、clear 广播可达；
  - **auth-off** /download/apk MD5 = 源 APK；**auth-on** 无 token 401、query-token 与 Header-token 下载 MD5 均一致；WS 无 token 拒绝、带 token 接受；
  - **桌面模式保持一条活跃 WS，PostMessage WM_CLOSE 关闭 HUD → 1.30 秒进程干净退出**（≤3s 达标）；
  - 退出后 tasklist 无 speech.exe / llama-server.exe / LiveSub-Hub.exe 残留，8000/8081/8082 端口全部释放，nvidia-smi 无引擎显存占用。

## 四、遗留事项（需真机人工复核）

1. Android 15 真机：Edge-to-Edge 遮挡修复效果、权限弹窗流程、旋转/深色切换、Tab 往返 WS 保持——代码与单测已就绪，按 audit-report.md 第五节清单过一遍。
2. 录音 180s 自动停止、切后台自动释麦上传——逻辑已实现并编译通过，需真机确认 UX。
3. P2-14/P2-15 属发布流程改进（口令外置、dist 配置向导），未在本轮处理。