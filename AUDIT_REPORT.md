# LiveSub-Hub 上线前全量代码审计报告

- 审计日期：2026-12-10
- 审计范围：`app/`（22 个 Python 文件，约 3900 行）、`app/server/static/`（app.js / index.html / sw.js）、`android/app/src/main/` 全部 Kotlin / XML / Gradle（约 1600 行 Kotlin）、`LiveSub-Hub.spec`、`scripts/`（构建与自检脚本）、`presets/`、`config.yaml`，以及 `.venv` 中实际安装的 uvicorn 0.56.0 / starlette / pyaudiowpatch 关键实现源码。
- 审计方式：**只读**。未修改任何业务代码、未重打包。所有结论均基于逐行阅读的源码，标注 `文件路径:行号`。三个关键疑点用托管 Python / Node 在隔离环境做了**纯逻辑复现**（不启动引擎、不联网、不写业务文件）：
  1. Web 前端 `app.js` 运行时 TypeError —— **已复现**（Node vm + DOM stub 执行真实 app.js，在 422 行抛出）；
  2. `PriorityGate` 取消竞态导致 MT 并发槽位永久泄漏 —— **已复现**（limit=1 一次竞态即全量死锁；limit=2 两次竞态后全量死锁）；
  3. WS 回放期间 `deque` 被并发修改抛 RuntimeError —— **已复现**。
- 静态检查：`python -m compileall app` 全部通过；`node --check` app.js / sw.js 语法通过（注意：语法通过≠运行正常，见 P0-1）。

---

## 一、总体上线就绪度评估

**结论：需重点返工（修完全部 P0 + 关键 P1 后方可真机上线）。**

当前版本存在 **4 个 P0**：其中 Web PWA 端因一个未定义 DOM 引用**整个前端 JS 初始化即崩溃**（字幕、翻译、控制全部不可用，属于"语法检查/肉眼看不出来、一打开就全挂"的典型）；MT 并发闸门存在**取消竞态导致的永久死锁**（真机上第三方客户端中断 SSE 即可能触发，之后所有翻译请求无限挂起）；Android 端 **targetSdk 35 未做任何 Edge-to-Edge / Insets 适配**（Android 15 真机上底部导航被手势条遮挡、划词浮窗按钮不可点）；录音权限**永久拒绝后无任何回调处理**（按钮永远无响应，用户无从恢复）。

核心风险摘要：
1. **Web 端全灭级前端 Bug**（P0-1）：`el.btnApplyServer` 未在 `el` 映射表中定义，`app.js:422` 直接 TypeError，其后所有初始化（含 APK 下载链接注入 token、WebSocket 连接、字幕渲染绑定）全部不执行。README/历史验收若声称"Web 端可用"，与当前源码不符。
2. **翻译链路慢性死亡**（P0-2）：`PriorityGate` 唤醒-取消竞态泄漏并发额度；叠加 SSE 客户端断开时序，真机高频触发后 MT 全量假死，且状态面板仍显示 `mt_ready=true`，极难排查。
3. **Android 15 真机 UI 硬伤**（P0-3）：全工程 0 处 insets 处理；`BottomNavigationView` 无 `fitsSystemWindows`，字幕页底部内容被系统栏覆盖。
4. **录音权限死路**（P0-4）：`requestPermissions` 后无 `onRequestPermissionsResult`，首次授权后必须再点一次才录音；永久拒绝后按钮永久失效且无引导。
5. 协议一致性总体**良好**（三端字段逐一比对通过，`id` 为 int/Long 一致，409/202 语义一致，鉴权覆盖完整、`/download/apk` 支持 query token；CSRF 疑点经 FastAPI 0.166 源码核对**不成立**），但存在**上传无体积上限**（P1-3）与 **token 经 URL 扩散**（P1-4）两处安全边界缺口。
6. PC 端热切换状态机设计正确（不会卡死在 switching），但**启动失败后 ERROR 态无法通过 UI 重试同模式**、`FileCapture` 的 WAV 回放路径**重采样器状态被污染**、HUD **穿透+淡出后存在找不到窗口的体验死角**等 P1 问题会显著影响实战。

---

## 二、分级缺陷清单

### P0（严重：必现崩溃 / 核心功能不可用 / 安全漏洞 / 资源泄漏）

---

**[P0-1] Web 前端初始化必现 TypeError，PWA 全部功能不可用**
- 位置：`app/server/static/app.js:422`（`el.btnApplyServer.onclick = ...`）；根因在 `app/server/static/app.js:18-29`（`el` 映射表）
- 代码级根因：`el` 对象只登记了 `serverAddr`、`connStatus` 等 24 个键，**没有 `btnApplyServer`**（index.html:103 的按钮 id 是 `btn-apply-server`，从未 `$("btn-apply-server")`）。执行到 422 行 `el.btnApplyServer.onclick` 时对 `undefined` 设属性，抛 `TypeError: Cannot set properties of undefined (setting 'onclick')`。该行位于 IIFE 顶层同步代码，异常导致其后所有语句不执行：437-468 屏幕常亮绑定、472-479 Tab 切换、485-488 **APK 下载链接 token 注入**、493-496 `clearLines()/refreshStatus()/connect()` 全部没有跑。
- 触发场景：任何浏览器打开 `http://<host>:8000/` **必现**。`connect()`/`refreshStatus()`（495/494 行）不执行 → WebSocket 永远不连（右上角恒"连接中…"）、字幕流全灭；Tab 切换绑定（472-479 行）不执行 → 翻译台/连接页不可达；485-488 行 APK 链接 token 注入不执行 → 开启 auth_token 时下载必 401。422 行之前已绑定的暂停/清空/字号/上传按钮虽可点击，但无状态数据渲染，整体等同不可用。`node --check` 语法通过、`scripts/phase2_api_check.py` 只测 HTTP API 不加载页面，故自动化测试完全测不到。**已用 Node vm + DOM stub 执行真实 app.js 复现，异常栈精确指向 app.js:422。**
- 最小修复建议：在 `el` 表中补 `btnApplyServer: $("btn-apply-server")`（一行）。同时建议给初始化段加 try/catch 上报，避免同类笔误再次全灭。

---

**[P0-2] MT 并发闸门 PriorityGate 唤醒-取消竞态：槽位永久泄漏 → 翻译全量死锁**
- 位置：`app/services/mt_service.py:111-140`（`acquire`/`release`/`_wake`）；触发链 `app/services/mt_service.py:255-266`（`stream` 的 `finally: release`）+ `app/server/api.py:511-523`（StreamingResponse）
- 代码级根因：`_wake()`（129-140 行）先 `self._active += 1` 再 `fut.set_result(None)`，把并发额度**提前授予**等待者；等待者在 `await fut`（119 行）被唤醒后、协程真正恢复前若被 cancel（`CancelledError` 在 120-123 行处理），只把 future 从队列移除——但此时 future 已被 `_wake` 弹出队列且 `_active` 已加 1，**这份额度永远不会归还**（等待者没进入 `try/finally release` 段）。`acquire` 的 except 分支只处理"还在队列里"的取消，处理不了"已授予未消费"的取消。
- 触发场景：第三方 OpenAI 客户端对 `/v1/chat/completions stream:true` 中途断开（划词工具超时、用户取消、沉浸翻译等很常见）→ Starlette 取消响应任务 → `stream()` 生成器在 `await gate.acquire` 或 `yield` 处收到 CancelledError。落在"已唤醒未恢复"窗口即泄漏 1 个额度。`config.yaml:61` `parallel: 2`，**泄漏 2 次后所有翻译（直播字幕译文、/api/translate、chat、audio+translate_to）永久排队挂起**，而 `mt_ready` 仍为 true，状态页无异常，只能重启进程。**已用真实源码类做纯逻辑复现：limit=1 一次竞态即死锁；limit=2 两次竞态后死锁。**
- 最小修复建议：`acquire` 的 `except CancelledError` 分支中，若 `fut.done() and not fut.cancelled()`（说明额度已授予）则调用 `self.release()` 再 raise；或改为 `_wake` 不预加 `_active`，由等待者恢复后自行 `+1`（需处理唤醒丢失）。修复后加一条"取消后额度守恒"的单测。

---

**[P0-3] Android targetSdk 35 未做 Edge-to-Edge 适配：Android 15 真机底部导航/浮窗按钮被系统栏遮挡**
- 位置：`android/app/build.gradle.kts:15`（`targetSdk = 35`）；`android/app/src/main/res/layout/activity_main.xml:8-19`（`content_frame` 与 `BottomNavigationView` 均无 insets 处理）；`android/app/src/main/res/layout/activity_quick_translate.xml:1-20`；`android/app/src/main/res/values/themes.xml:6-16`；全工程 grep `fitsSystemWindows|WindowInsets|enableEdgeToEdge` **0 命中**
- 代码级根因：targetSdk 35 在 Android 15 上强制 Edge-to-Edge，窗口内容延伸到状态栏/导航栏之下，`android:statusBarColor`（themes.xml:9）已废弃无效。工程没有任何 `setOnApplyWindowInsetsListener` / `fitsSystemWindows` / `windowInsets` padding。`activity_main.xml` 的 `BottomNavigationView` `layout_gravity="bottom"` 会顶到屏幕物理底边，被手势条/三键导航覆盖；`fragment_subtitles.xml` 底部提示与 `text_switching` 同样被压住；`activity_quick_translate.xml` 根 FrameLayout `match_parent` 全屏、卡片 `layout_gravity="center"`，横屏或键盘弹出时底部按钮行（重翻/复制/打开设置）可落到导航栏之下不可点。
- 触发场景：Android 15（Pixel / 三星 OneUI 7 等）真机**必现**：底部导航三项按钮点击区与手势条重叠，误触返回桌面；字幕页最后一条字幕被遮。Android 14 及以下不受影响，故模拟器/旧机测不出。
- 最小修复建议：MainActivity/QuickTranslateActivity `onCreate` 中对根视图 `ViewCompat.setOnApplyWindowInsetsListener`，把 `systemBars()` insets 设为根 padding（浮窗还需叠加 `ime()` insets）；或暂时 `targetSdk 34` 规避（不推荐长期）。

---

**[P0-4] Android 录音权限流程断裂：授权后不自动开始，永久拒绝后按钮永久无响应**
- 位置：`android/app/src/main/java/com/livesub/hub/ui/desk/DeskFragment.kt:109-130`；全工程 grep `onRequestPermissionsResult` **0 命中**
- 代码级根因：`btnRecord` 点击时若无权限，走 `ActivityCompat.requestPermissions(...)`（116-119 行）后直接 `return@setOnClickListener`。Fragment 没有覆写 `onRequestPermissionsResult`，也没有用 `registerForActivityResult(RequestPermission())`——授权结果**无人消费**。用户点"允许"后回到界面，什么都没发生（要再点一次才录）；若用户勾选"不再询问"（Android 11+ 两次拒绝即等效永久拒绝），`requestPermissions` 直接静默返回 denied，按钮从此每次点击都走同一条静默路径，**无任何提示、无跳转设置引导**。不崩溃，但功能死路。
- 触发场景：真机首次使用录音；或用户拒绝过一次后。测试脚本/单元测试无法覆盖系统权限弹窗。
- 最小修复建议：改用 `registerForActivityResult(ActivityResultContracts.RequestPermission())`，回调里 granted→`recorder.start()`，denied→区分 `shouldShowRequestPermissionRationale`，永久拒绝时 Snackbar 提供"去设置"Intent（`ACTION_APPLICATION_DETAILS_SETTINGS`）。

---

### P1（高风险：真机高频坑 / 并发竞态 / 权限或旋屏异常 / 体验硬伤）

---

**[P1-1] WS 字幕回放遍历裸 deque，与 ASR 发布并发时抛 RuntimeError，新连接丢历史字幕**
- 位置：`app/server/api.py:682-683`（`for entry in ctx.pipeline.recent: await websocket.send_json(...)`）；写入方 `app/core/pipeline.py:254`（`self.recent.append(entry)`）
- 代码级根因：`recent` 是 `deque(maxlen=30)`（pipeline.py:53）。回放循环每次 `await send_json` 让出事件循环，`_asr_loop` 恰在此窗口 `append`（maxlen 满时还会 popleft），deque 迭代器检测到版本变化抛 `RuntimeError: deque mutated during iteration`。该异常被 694 行的 `except Exception` 吞掉并**直接关闭这条 WS**——手机刚连上就被断开，靠客户端重连兜底；直播高频出字幕时新设备接入反复失败。**已纯逻辑复现。**
- 触发场景：直播持续出字幕时，手机扫码新开 PWA / Android 切回字幕页重建 WS。字幕越密越容易命中。
- 最小修复建议：回放前快照 `for entry in list(ctx.pipeline.recent):`（一行）。

---

**[P1-2] ASR 引擎启动失败后，HUD 与 Android 无法重试同一模式；ERROR 态恢复路径缺失（Web 端可重试）**
- 位置：`app/core/process_manager.py:394-410`（`request_switch`）；`app/ui/overlay.py:742-747`（`_mode_changed` 只在 `mode != 当前 asr_mode` 时才发起）；Android `SubtitlesFragment.kt:219-225`（`mode != st.asrMode` 拦截）
- 代码级根因：启动失败后 `asr_state=ERROR` 而 `asr_mode` 保持原值（如 `ja`）。`request_switch` 本身允许 ERROR 态重发同模式（404 行只在 READY 时拒绝同模式），**但 HUD 与 Android 把"当前模式的 chip/下拉项"视为已选中**：HUD `_mode_changed` 746 行 `mode != self._status.get("asr_mode")` 不成立；Android 220 行 `mode != st.asrMode` 拦截。点当前模式无任何请求发出，只能先切到别的模式再切回来（两次 20 秒热切换），或重启整个程序。Web 端核对后确认**可以**重试：`app.js:218-234` 的 `switchMode` 不做当前模式判断，chip 对当前模式也可点击（app.js:165-172），ERROR 态下服务端会接受同模式重发。
- 触发场景：显卡驱动更新后 Vulkan 设备号变化、模型文件被移动、启动超时（`_start_asr` 374 行抛错）→ ERROR。真机并不罕见。
- 最小修复建议：三端在 `asr_state == "error"` 时允许点击当前模式重发（HUD 判断加 `or self._status.get("asr_state") == "error"`；Web/Android 同理），或托盘加"重启识别引擎"菜单项。

---

**[P1-3] `/v1/audio/transcriptions` 无文件体积上限、无上传超时；大文件全量读入内存并长时间独占 ASR 信号量**
- 位置：`app/server/api.py:550-577`（`content = await file.read()` 无上限）；`app/services/asr_service.py:106`（`Semaphore(1)`）、`asr_service.py:197-204`（上传转写与直播共用同一信号量，httpx 超时 60s）
- 代码级根因：① `await file.read()` 把整个上传体读进内存，无 `max_size` 校验。核对本机 FastAPI 0.166.0：`FastAPI()` 的 `max_body_size` 默认 `None`（applications.py:866-891，无限制），`create_app`（api.py:389）未传该参数；Starlette 1.10 表单解析的 `max_part_size=1MB` 只限**非文件字段**，文件部分先 spool 到磁盘再被 `file.read()` 全量拉进内存——数 GB 文件即可打爆网关内存；② 转写在 `Semaphore(1)` 内执行，60s httpx 超时期间**直播字幕流水线完全停摆**（`_asr_loop` 的 `transcribe` 排队等锁）；③ 无上传读取超时保护。恶意/误操作的大文件既伤内存又伤直播。
- 触发场景：手机选了一个长视频音轨/无损 WAV 上传；或第三方客户端批量灌音频。
- 最小修复建议：路由内先查 `file.size`（Starlette UploadFile 有 spool 大小）或分块读并累计超限即 413；建议上限 25-50MB；上传转写与直播分设信号量或给上传单独低优先级闸门。

---

**[P1-4] 开启 auth_token 时 token 经 URL 明文扩散（二维码/日志/浏览器历史）；CSRF 经核对不成立**
- 位置：`app/server/api.py:446`（QR URL 拼 `?token=`）、`app/main.py:288, 358-359`（托盘打开/announce 同样带 token）、`app/server/api.py:223`（query token 认证）
- 代码级根因：token 以 query 参数进入浏览器历史、Referer（PWA 内跳转第三方资源时）、uvicorn/代理访问日志与 `logs/app.log`（announce 打印完整 URL）。局域网威胁模型下可接受，但 Tailscale 多人共享场景 token 泄漏面偏大。**CSRF 部分经源码核对后撤回**：本机实际安装 FastAPI 0.166.0（`.venv/Lib/site-packages/fastapi/routing.py:427,483-495`）默认 `strict_content_type=True`——`text/plain` 的 POST body 不会被解析为 JSON，而是原始 bytes 进 pydantic v2 `validate_python` → model_type 校验错误 → 422，**简单跨站请求打不动控制路由**；`application/json` 跨站必触发 CORS 预检且无 CORS 中间件放行。结论：无 CSRF 写漏洞，仅 token 卫生问题。
- 触发场景：共享 Tailscale 网络、日志被第三方收集。
- 最小修复建议：文档引导 token 走 Header；announce/日志对 token 脱敏；保留 query token 仅用于扫码首跳，PWA 拿到后改存 localStorage 并从 URL 清除（history.replaceState）。

---

**[P1-5] Android 录音无内存上限 + 无界 ShortArray 反复扩容：长录音 OOM / 卡顿**
- 位置：`android/app/src/main/java/com/livesub/hub/audio/Recorder.kt:48-74`（每 100ms `ShortArray(existing.size + read)` 全量拷贝追加）；`Recorder.kt:79-93`（stop 时 `WavEncoder.encode` 再复制 2 份）
- 代码级根因： PCM 以 `ShortArray` 累积，每 100ms 重新分配+`System.arraycopy` 整个历史（O(n²) 拷贝）。16kHz 下 10 分钟 ≈ 19.2MB short（38.4MB 字节），stop 时 `ByteBuffer.allocate(dataBytes)` + `ByteArrayOutputStream.toByteArray()` 又各复制一份，峰值 ≈ 4 倍。无时长上限、无自动分段。用户忘按停止（按钮文案只有"停止录音"），30 分钟即 ~230MB 峰值，中低端机 OOM 或严重 GC 抖动；且上传侧 OkHttp 默认 writeTimeout 10s（LiveSubApp.kt:10-14 只设了 connect 5s / read 60s / ping 15s），大 WAV 在慢 Wi-Fi 下 10s 写不完即 `SocketTimeoutException`。
- 触发场景：真机长录音；弱网上传大文件。
- 最小修复建议：`ByteArrayOutputStream`/环形缓冲替代数组扩容；加 60-120s 自动截断；OkHttp 补 `writeTimeout(60s)`（上传大文件必需）。

---

**[P1-6] Android 录音不随生命周期暂停：切后台/锁屏后麦克风持续占用**
- 位置：`android/app/src/main/java/com/livesub/hub/ui/desk/DeskFragment.kt:226-229`（仅 `onDestroyView` 释放）；全工程无 `onPause/onStop` 处理（grep 0 命中）；`Recorder.kt` 无线程中断兜底
- 代码级根因：录音释放只挂在 `onDestroyView`。用户按 Home/锁屏时 Fragment 仅走 `onPause/onStop`，视图不销毁 → `AudioRecord` 持续采集、后台线程持续扩容缓冲。Android 10+ 后台麦克风会被系统静音（采集全 0），Android 14+ `RECORD_AUDIO` 前台服务类型缺失时后台录音直接受限；用户回来看到"停止录音"仍在计时，实际录到一段静音，且隐私指示器长亮。旋转场景因 `configChanges="orientation|screenSize|keyboardHidden"`（AndroidManifest.xml:25）Activity 不重建、Fragment 视图也不重建，麦克风不释放但也不崩溃——**但底部导航切换（replace 事务）会销毁 DeskFragment 视图**，此时 `recording` 标志位随 Fragment 实例存续与否而定：`MainActivity.kt:26-28` 每次导航都 `new DeskFragment()`，旧实例 `onDestroyView` 会 stop——录音数据**直接丢弃**（stop 返回的 WAV 无人接收），用户白录。
- 触发场景：录音中切后台/锁屏/切 Tab。真机高频。
- 最小修复建议：`onPause` 时若 recording 则自动 stop 并保存/上传（或至少提示）；导航切换销毁前把未上传 PCM 移交 ViewModel/应用级缓存。

---

**[P1-7] Android 划词浮窗旋转即销毁重建 + noHistory：翻译结果丢失、飞行中请求悬空**
- 位置：`android/app/src/main/AndroidManifest.xml:33-38`（QuickTranslateActivity **无 configChanges**，且 `noHistory="true"`）；`android/app/src/main/java/com/livesub/hub/ui/quick/QuickTranslateActivity.kt:32-79`（无 savedInstanceState 恢复、无 ViewModel）
- 代码级根因：与 MainActivity 不同，浮窗 Activity 未声明 `configChanges`，旋转/深色切换/分屏都会销毁重建：`sourceText` 从 intent 重新提取（PROCESS_TEXT 的 intent 仍在，尚可恢复原文），但**已返回的译文、目标语言选择全部丢失并自动重新发起翻译**（onCreate 63 行无条件 translate）。`noHistory` 使用户切走再回来时 Activity 直接 finish。协程挂在 `lifecycleScope`，销毁时会被取消——`withContext(Dispatchers.IO)` 内的 OkHttp `execute()` 是阻塞调用**不响应协程取消**，请求继续跑完，但回来后 `textDst.text = ...` 操作的是已销毁 Activity 的 View 引用：不崩溃（View 对象还在内存，只是脱离窗口），但白白消耗一次翻译且电量/流量浪费；快速旋转多次会叠加多个在飞请求。
- 触发场景：Android 15 真机横竖屏切换、深色模式定时切换、折叠屏展开。
- 最小修复建议：给 QuickTranslateActivity 加 `android:configChanges="orientation|screenSize|keyboardHidden|uiMode"`，或用 ViewModel 保存译文；OkHttp 改 `enqueue` + `callback.cancel()` 跟随生命周期。

---

**[P1-8] Android 字幕页底部导航每次点击都新建 Fragment：WS 频繁重建、字幕列表清零**
- 位置：`android/app/src/main/java/com/livesub/hub/ui/main/MainActivity.kt:19-30`（`setOnItemSelectedListener` 每次 `replace(R.id.content_frame, SubtitlesFragment())`）；`SubtitlesFragment.kt:32-34, 44, 130-133`（lines/ids/status 为 Fragment 字段，`onDestroyView` 时 `ws.shutdown()`）
- 代码级根因：导航到"翻译台/连接"再回"字幕屏"，走的是全新 `SubtitlesFragment()`：旧 WS `shutdown()`（scope.cancel），新 WS 从退避 1s 重连；`lines/ids` 清零。所幸服务端 `recent` 回放能补最近 30 条（api.py:681-683），但受 P1-1 竞态影响回放可能失败；连接状态徽章闪断。**旋转场景反而安全**：MainActivity 声明了 `configChanges`（Manifest:25），旋转不重建，WS 不断、`keepScreenOn` 保持（SubtitlesFragment.kt:55-57 挂在 view 上，view 未销毁）——这一点核对结论与"旋转必丢"预期相反，属实现正确项。真正的坑是 **Tab 往返**与 **系统深色模式切换（uiMode 不在 configChanges 里 → Activity 重建 → 全部状态丢失且 `savedInstanceState != null` 时不重选 nav_subs，FragmentManager 恢复旧 Fragment，但 WS/列表仍重建）**。
- 触发场景：用户看完翻译回字幕页；日落后系统自动切深色主题。
- 最小修复建议：三个 Fragment 用 `FragmentTransaction.hide/show` 复用实例（或 ViewPager2+adapter）；`configChanges` 补 `uiMode`；WS 客户端提升到 Application/ViewModel 级共享。

---

**[P1-9] HUD 鼠标穿透 + 空闲淡出叠加后：窗口全透明且不可点，普通用户找不到恢复入口**
- 位置：`app/ui/overlay.py:711-735`（`set_click_through` 开穿透后 toolbar.hide、`_hover=False`）；`overlay.py:675-694`（`_check_idle` 只看 `_hover`，穿透时永远 False → 8s 后淡出到 opacity 0）；`overlay.py:781-787`（`enterEvent` 穿透时直接 return，鼠标无法唤醒）
- 代码级根因：开穿透（Ctrl+Alt+T）后鼠标事件全部穿过窗口，`_hover` 恒 False；无新字幕 8 秒后 `_fade` 把 windowOpacity 拉到 0。此时窗口既看不见也点不到，**唯一恢复手段是记住 Ctrl+Alt+T/Ctrl+Alt+H 热键或托盘菜单**。若热键恰被其他软件占用（hotkeys.py:85-89 注册失败仅托盘气泡提示一次），用户就彻底失联。`paintEvent` 的定位框只在 `_hover or locate_until` 时绘制（overlay.py:858），穿透态下不 hover，定位框也不出现——"0% 透明度定位框"机制在穿透场景失效。字幕来了会 `wake()`（add_subtitle → wake，overlay.py:568），但游戏静音时段就是永久隐身。
- 触发场景：用户开穿透打游戏，暂停/静音 8 秒后想调整设置。
- 最小修复建议：穿透开启时禁用空闲淡出（`_check_idle` 加 `if self._click_through: return`），或淡出下限保持 0.15 透明度；托盘"显示/置顶"已有 `force_locate` 兜底，建议穿透 toast 里提示托盘路径。

---

**[P1-10] `switch_asr_mode`（"阻塞变体"）为无调用方的死代码，异常契约与 HTTP 层不一致**
- 位置：`app/core/process_manager.py:426-429`
- 代码级根因：注释声称"Blocking variant, used by the CLI and tests"，grep 全工程**无任何调用方**（CLI 主路径走 `--mode` 初始配置，scripts 走 HTTP）。`await self.request_switch(mode)` 对 Task 的 await 本身正确（会等切换完成），但 `request_switch` 同步抛出的 `SwitchInProgress/KeyError/ValueError` 会直接冒泡，与 HTTP 层 409/400/200-noop 的语义映射（api.py:611-618）脱节；未来维护者按注释误用即踩坑。从未被任何测试 exercised。
- 触发场景：维护期误用。
- 最小修复建议：删除，或补齐异常映射与单测后再保留。

---

**[P1-11] SSE 代理把上游错误以 HTTP 200 + 中断流呈现，且 `stream()` 在非 200 时抛异常的时机在响应头已发出之后**
- 位置：`app/server/api.py:511-523`（先返回 StreamingResponse 再由生成器执行）；`app/services/mt_service.py:257-266`
- 代码级根因：`ctx.mt.stream(...)` 是异步生成器，`_require_ready`/`build_prompt`/`acquire` 都在**首次迭代**时才执行——此时 StreamingResponse 已把 `200 OK` + `text/event-stream` 发给客户端。上游 llama-server 返回非 200（模型 OOM、槽满）时 262 行 raise RuntimeError，Starlette 只能中断连接：客户端看到 200 后流被掐断，没有 OpenAI 规范的 `error` 事件，第三方客户端表现为"卡住/空结果"而非明确报错。客户端中途断开本身处理正确（生成器 GeneratorExit/CancelledError → finally release，不泄漏 httpx 连接），**但叠加 P0-2 的闸门竞态就是事故链**。空 chunk 由 `aiter_raw` 透传，无解析开销，无问题。
- 触发场景：llama-server 崩溃后第三方客户端发起流式翻译。
- 最小修复建议：在返回 StreamingResponse 前先 `await` 一个"预检+首块"步骤（或把 `_require_ready` 提到路由层），错误时走 JSON 503；流中错误补发 `data: {"error":...}` 再结束。

---

**[P1-12] Web 端 `state.lines` 以 `msg.id` 为键，但服务端重启后 id 从 1 重计：旧节点残留、译文回填错位**
- 位置：`app/server/static/app.js:106-136`（`state.lines.set(msg.id, node)` / `fillTranslation` 按 id 查 node）；`app/core/pipeline.py:52, 211`（`utterance_id` 进程内自增，重启归零）
- 代码级根因：PWA 长驻（尤其加到主屏幕后），PC 端重启程序后 WS 自动重连成功，新字幕 id 从 1 开始。`lines.set(1, 新node)` 覆盖 Map 键但**旧 DOM 节点还挂在 `el.subs` 里**（只有 `clear` 事件或超 40 条才移除），页面同时出现新旧两条"id=1"；随后 `translation id=1` 回填到 Map 里的新节点——旧节点永远"…"。视觉上字幕重复/滞留。Android 端同样以 Long id 为键（SubtitlesFragment.kt:180-184），重启后同理，但 Android 重建 Fragment 时列表清零，影响小于 PWA。
- 触发场景：PC 端升级/崩溃重启，手机 PWA 不刷新继续用。真机必然遇到。
- 最小修复建议：status 快照带 `session_id`（进程启动 uuid），客户端检测到变化即 clearLines；或 id 改用 `时间戳*1000+seq` 单调不回绕。

---

**[P1-13] `Hub.broadcast` 串行 await 每个客户端：一个慢手机能拖住整个事件广播链**
- 位置：`app/server/api.py:172-182`（`for ws in list(...): await ws.send_json(payload)`）
- 代码级根因：`send_json` 对端 TCP 窗口满（手机锁屏后 Wi-Fi 休眠、弱网）时会阻塞在 transport 背压上，无超时。广播由 `publish`（pipeline）与 `broadcast_status` 调用，均在核心事件循环里串行 await——**一台失联手机可让字幕发布/状态更新挂起数秒到数十秒**，所有其他客户端跟着延迟；期间 `_asr_loop` 的 publish 也被卡住，形成端到端延迟毛刺。dead 检测只在抛异常后生效，TCP 半开连接不抛异常。
- 触发场景：多台手机连接，其中一台锁屏/走远。多设备家庭场景常见。
- 最小修复建议：每客户端 `asyncio.wait_for(ws.send_json(...), timeout=2)` 超时即踢；或每客户端独立发送队列（丢旧保新）。

---

**[P1-14] Android 手输地址保存即覆盖 prefs，验证失败也不回滚；历史点击用旧 token 验证新地址**
- 位置：`android/app/src/main/java/com/livesub/hub/ui/connection/ConnectionFragment.kt:140-158`（`verify` 第一行 `prefs.saveServer(baseUrl, token)` 后才发请求）；`ConnectionFragment.kt:71-74`（历史行点击 `verify(address, prefs.token)`）
- 代码级根因：① "保存并验证"实际是"先保存后验证"：地址打错一位 → prefs 已污染，字幕页/浮窗立刻改连错误地址，验证失败仅 Snackbar 提示，不回滚。② 历史列表存的是 baseUrl 不含 token（Prefs.kt:49-53），点击历史行用**当前 token** 去连历史服务器——家里/公司两台网关 token 不同即 401，用户以为"历史记录坏了"。③ 修改地址后字幕页 WS 不会立即重连（SubtitleWsClient 只在 onFailure/onClosed 后按退避重连，`connectOnce` 每轮重读 prefs.baseUrl——旧连接不断开就永远连旧地址；ConnectionFragment 保存成功后没有任何"通知字幕页重建 WS"的机制，用户必须手动切一次 Tab）。核对 `SubtitleWsClient.kt:85-93`：baseUrl 是**每次重连时**读取，因此"改地址后立刻生效"仅在旧连接恰好断开时成立。
- 触发场景：换网络环境（家↔公司/Tailscale）、手误输错地址。
- 最小修复建议：验证成功再 saveServer；历史记录存 (url, token) 对；保存成功后广播事件让 SubtitleWsClient 主动 `stop()+start()`。

---

**[P1-15] 桌面退出竞态：`force_quit` 强杀引擎后 backend loop 仍在跑，`shutdown()` 可能对已关闭 httpx client 二次操作**
- 位置：`app/main.py:291-308`（10s force_timer → `force_kill_all` + `app.quit()`）；`main.py:351-353`（`app.exec()` 返回后 `thread.join(timeout=15)`，daemon 线程）；`main.py:114-121`（shutdown 顺序）
- 代码级根因：正常退出链是 `request_quit → stop_event → server.should_exit → shutdown`。若 uvicorn 因存活 WS 等待（uvicorn 0.56 `server.py:296` `timeout_graceful_shutdown=None` 时**无限等**，本项目未设置该参数），10s 后 `force_quit` 只杀引擎并 `app.quit()`，**没有取消 backend loop**；`thread.join(15)` 超时后主线程直接 return，daemon 线程带着未完成的 shutdown 被硬弃——`ProcessManager.stop()` 里 `_client.aclose()` 可能没跑，Job Object 句柄靠进程退出兜底关闭（KILL_ON_JOB_CLOSE 保证引擎不残留，这点设计正确）。风险在于：`atexit.force_kill_all`（process_manager.py:217）与 `aboutToQuit` 的 `force_kill_all`（main.py:333）和 backend 线程 `shutdown` 的 `processes.stop()` **三方并发调用 `_Engine.kill()`**，`self.proc` 读改无锁：可能双重 `taskkill`（无害）或 `proc.wait` 竞态 AttributeError（`kill` 内 `self.proc=None` 后另一线程正用 `self.proc.poll()`）。异常会被 atexit/except 吞，但日志脏、偶发退出码异常。
- 触发场景：手机 WS 连着时点托盘退出（uvicorn 等 WS 关闭，Android 客户端 OkHttp ping 15s 才发现断链）→ 10s 强杀路径。
- 最小修复建议：uvicorn Config 加 `timeout_graceful_shutdown=3`；`force_quit` 里先 `loop.call_soon_threadsafe` 取消 serve 任务；`_Engine.kill` 加线程锁或幂等保护。

---

### P2（中低风险：边界条件 / 代码异味 / 可维护性改进）

---

**[P2-1] `_Engine.spawn` 日志句柄依赖 GC 关闭：Popen 失败路径无显式 close**
- 位置：`app/core/process_manager.py:170`（`handle = open(self.log_path, "ab", buffering=0)` 传给 Popen 后无显式 close）
- 根因：CPython 下局部变量 `handle` 在 `spawn` 返回后引用计数归零即析构关闭，**非持久泄漏**（经核对修正定性）；但 Popen 抛异常（exe 不存在/权限）时同样只靠 GC 兜底，且写法依赖运行时实现细节。热切换频繁场景下建议确定性关闭。
- 触发场景：Popen 启动失败（exe 缺失/被占用）路径；非 CPython 运行时。
- 建议：`spawn` 内 `try: Popen... finally: handle.close()`。

**[P2-2] `vad_model_path` 兜底返回不存在的路径，SileroVAD 构造抛裸异常无用户提示**
- 位置：`app/core/paths.py:50`（全部候选不存在时 `return Path(configured)`）；`app/audio/vad.py:40-42`（`ort.InferenceSession(str(model_path))` 直接抛 onnxruntime NoSuchFile）
- 根因：config.yaml:80 配了 `D:/work/models/silero_vad.onnx` 绝对路径，换机器部署若忘改且 `_MEIPASS` 无 bundled 模型（build_desktop.py:75 只 WARNING 不阻断），`LivePipeline.__init__` 抛异常 → `build_context` 无捕获 → 桌面模式启动即崩（windowed 下无控制台，用户只见闪退）。frozen 正常构建时 `_internal/silero_vad.onnx` 已确认存在（实测 dist 目录），开发态依赖 D 盘绝对路径。
- 触发场景：换机部署忘改 config 绝对路径且打包时未找到 VAD 模型（build 脚本仅 WARNING）。
- 建议：paths 层找不到时抛带明确文案的 FileNotFoundError；main 入口捕获并弹 QMessageBox。

**[P2-3] `FileCapture._run` WAV 尾帧丢弃 + `wave` 模块只支持 PCM16**
- 位置：`app/audio/capture.py:264-287`
- 根因：`take` 对齐 512 后 `pending` 里不足一帧的尾巴在文件读完 break 时丢弃（最多 511 样本 ≈32ms，可接受）；`wave.open` 遇 float32 WAV/非 PCM 编码抛 Error，`_run` 线程无 try/except → 线程静默死亡，CLI 用户以为卡住。另 277 行条件表达式两个分支各调用一次 `r.process(b)`，**每块恰好一次**（经数值复现确认无双重调用问题，波形正确），但写法极易被误改成双调用，建议提取局部变量。
- 触发场景：CLI --audio-file 喂入 float32/非 PCM WAV；或文件尾部不足一帧。
- 建议：`_run` 包 try/except 记日志；尾帧 flush；文档注明仅支持 PCM16 WAV。

**[P2-4] `LoopbackCapture._pick_device` 每次重连全量枚举 + 双 PyAudio 实例开销**
- 位置：`app/audio/capture.py:108-127`（`list_loopback_devices()` 建一个 PyAudio 枚举后 terminate，紧接着又建一个取 default）；`capture.py:35-55`
- 根因：设备拔插风暴时每 5s 重连都双初始化 PortAudio（WASAPI 枚举耗时可达数百 ms），且 `get_default_wasapi_loopback` 在无默认设备时抛异常未捕获 → `_open` 的调用方 `_run` 209-213 行没有 try 包裹 `_pick_device`（只包了 read）——**`_open()` 内 135 行 `self._pick_device()` 若抛异常，直接击穿 `_run` 线程**，内录永久停止且无重连。触发：系统无任何输出设备（拔光 USB 声卡）瞬间恰逢重连。
- 触发场景：系统瞬间无任何输出设备（拔光 USB 声卡）恰逢 5s 重连窗口。
- 建议：`_open` 整体 try/except；枚举复用单 PyAudio 实例。

**[P2-5] `UiState.save` 非原子写：断电/崩溃可留下半截 JSON**
- 位置：`app/ui/settings.py:89-95`（`write_text` 直接覆盖）
- 根因：写入中途进程被杀 → ui_state.json 截断。`_load` 有 JSONDecodeError 兜底（44-46 行）回默认值，**不崩溃但丢全部窗口偏好**。另 `_sanitize` 只在 `_load` 调用，`set()` 写入的 x/y 不校验（拖到负坐标副屏后保存，重启由 `safe_geometry` 兜底重置，overlay.py:78-104，逻辑闭环正确）。
- 触发场景：拖动窗口后 600ms 保存窗口期内进程被杀/断电。
- 建议：写临时文件 + `os.replace` 原子替换。

**[P2-6] Web `api()` 401 重试递归无深度限制 + prompt 阻塞**
- 位置：`app/server/static/app.js:47-54`
- 根因：token 错误时每次请求都 prompt；用户输错再输错形成递归链（每层 await），并发多个请求同时 401 会弹多个 prompt。且 `prompt` 在部分 PWA standalone 模式被禁用返回 null → 静默失败。修复 P0-1 后此路径才会真正跑到。
- 触发场景：token 输错反复重试；PWA standalone 下 prompt 被禁。
- 建议：401 处理加全局单飞锁与重试上限。

**[P2-7] `sw.js` 缓存策略会把带 token 的 API 响应缓存进 CacheStorage**
- 位置：`app/server/static/sw.js:44-47`（`/api/`、`/v1/` network-first，**catch 后 fallback `caches.match(request)`**；而 49-58 行通用分支对 `response.ok && type==="basic"` 会 `cache.put`）
- 根因：GET `/api/status?token=xxx` 断网时走 46 行 fallback 读缓存；但通用分支不会缓存 /api/（44 行提前 return），所以实际只有 shell 被缓存——核对后确认 **API 响应不会被写入缓存**，46 行的 `caches.match` 永远 miss，属死代码而非泄漏。真正的边界：`/download/apk?token=...` 走通用分支，**APK 二进制（几十 MB）连同 token URL 一起被 cache.put 持久化**，且下次同 URL 直接命中缓存——用户改了 token 后旧 URL 仍可下载（本地缓存，无鉴权绕过远端，但 token 残留在 CacheStorage）。
- 触发场景：用户下载过 APK 后更换 auth_token，旧 token URL 仍命中本地缓存。
- 建议：sw.js 对 `/download/` 路径直接 return 不拦截。

**[P2-8] Android `ServerStatus.fromJson` 对 `presets` 数组元素用 `getJSONObject` 而非 opt：畸形载荷抛异常被 WS 层吞掉**
- 位置：`android/app/src/main/java/com/livesub/hub/net/Models.kt:34`（`arr.getJSONObject(idx)`）；`SubtitleWsClient.kt:157-159`（catch 吞掉）
- 根因：服务端正常时无碍；网关被代理/劫持返回畸形 JSON 时整条 status 静默丢弃，UI 停留在旧状态无提示。与外层 `optString` 的防御风格不一致。
- 触发场景：网关响应被代理/劫持改写为畸形 JSON。
- 建议：统一 opt + 跳过坏元素。

**[P2-9] Android 扫码拒绝相机权限：ZXing 库直接 finish，无引导**
- 位置：`android/app/src/main/java/com/livesub/hub/ui/connection/ConnectionFragment.kt:85-92`（`ScanOptions` 未设 `setCameraId`/权限提示；zxing-android-embedded 4.3.0 的 CaptureActivity 在权限拒绝时自行 finish 返回 canceled）
- 根因：`barcodeLauncher` 回调只处理 `result.contents != null`（35-37 行），取消/拒绝静默返回。不崩溃（库内已处理），但用户不知道要去设置开权限。畸形二维码路径核对安全：`QrParser.parse` 全 try/catch（QrParser.kt:22-36），非 http 内容返回 null → Snackbar"二维码无法识别"（ConnectionFragment.kt:133-135），**无崩溃**。
- 触发场景：用户拒绝相机权限（含"不再询问"）后点扫码。
- 建议：回调里区分 canceled 并提示手动输入兜底。

**[P2-10] `QuickTranslateActivity` 超长文本无截断：全文塞 TextView + 全文发翻译**
- 位置：`android/app/src/main/java/com/livesub/hub/ui/quick/QuickTranslateActivity.kt:46-51, 125`；`activity_quick_translate.xml:38-43`（quick_src 无 maxLines/scroll）
- 根因：ACTION_SEND 可能传入整篇文章（数百 KB）。`textSrc.text = sourceText` 让 wrap_content TextView 撑到数千行，卡片超出屏幕（根布局无 ScrollView），按钮被推出屏外不可点；同时全文发给 MT（max_tokens_api=512 只限输出不限输入，ctx 2048 溢出上游报错）。null/纯空白路径核对安全：`extractText` trim 后空串 → finish（47-50 行），**无崩溃**。
- 触发场景：从浏览器"分享"整篇文章到 LiveSub 翻译。
- 建议：sourceText 截断到 ~2000 字符 + quick_src maxLines=6 + 卡片套 ScrollView。

**[P2-11] 术语表过滤 `filter_glossary` 子串匹配无词界：英文短词误命中**
- 位置：`app/services/mt_service.py:57-66`（`src.lower() in lowered`）；预设示例 `presets/fps_en.yaml`（push/buff/camp 等短词）
- 根因：`push` 命中 `pushing/pushover`（可接受），但 `buff` 命中 `buffer/buffet`、`camp` 命中 `campaign/camping`——把无关词注入 Hy-MT3 术语块诱导误译。中文/日文无词界问题（子串即语义单元）；英→中方向 `want_chinese=True` 全保留，中→英时 `looks_chinese(dst)` 过滤中文目标词（63-64 行）逻辑正确；无预设时 `_glossary` 返回 []（api.py:365-369）安全。大小写：`lower()` 双侧统一，正确。
- 触发场景：英文原文含 buffer/campaign 等含短术语子串的词。
- 建议：英文源词用 `\b` 词界正则匹配。

**[P2-12] `extract_translation_request` 目标语言嗅探可被正文注入**
- 位置：`app/server/api.py:256-317`（`_TARGET_ZH/_TARGET_EN` 在 system+user 全文里搜"翻译成X"）
- 根因：待翻译正文本身含"翻译成英文"字样（如翻译一篇讲翻译的文章）会被误判目标语言，覆盖调用方默认值。`_OFFICIAL_TAIL` 剥离官方模板正确；多 user 消息取最后一条（299 行）符合"单条 user"规范；system 100% 剥离（291-294 行只收集不转发），`mt_service._body:186` 确认只发单条 user——**核心规范达标**。
- 触发场景：待翻译正文本身含"翻译成X"字样。
- 建议：嗅探仅扫 system 与 user 消息的首行指令区，或提供显式 `target_lang` 扩展字段。

**[P2-13] `pyproject.toml` 声明 `keyboard` 依赖但代码从未使用**
- 位置：`pyproject.toml:19`（`keyboard>=0.13.5`）；grep 全工程无 import
- 根因：keyboard 库带全局键盘钩子（正是 hotkeys.py:3-5 注释声明要避免的反作弊风险源），虽未 import 不会运行，但装在环境里属多余攻击面/依赖漂移。
- 触发场景：依赖审计/供应链扫描；无运行时触发。
- 建议：移除依赖。

**[P2-14] Android 签名口令硬编码于构建脚本与 Gradle；自签证书 CN=Dev**
- 位置：`android/app/build.gradle.kts:26-28`（storePassword/keyPassword 明文 `"livesub"`）；`scripts/build_android.py:38`
- 根因：局域网自用 APK 可接受，但 keystore.jks 已在仓库目录（.gitignore 已排除，git ls-files 确认未跟踪——**合规**）；`isMinifyEnabled=false`（build.gradle.kts:35）确认 **Release 未开 R8/混淆**，不存在反射/JSON/OkHttp/ZXing 被混淆的运行时风险（org.json 是系统 API、OkHttp 4.12 自带 consumer rules、ZXing 无反射敏感点）。代价是 APK 体积大、无 shrink。签名 v1+v2 由 AGP 8.7 默认处理，minSdk 26 下 v2 必需已满足。
- 触发场景：构建脚本/Gradle 文件泄漏到公开仓库时口令一并暴露。
- 建议：口令移入 local.properties/环境变量；正式发布前开 minify 并补 keep 规则再全量回归。

**[P2-15] `config.yaml` 与 `config.example.yaml` 内容相同且含开发机绝对路径，随 dist 分发**
- 位置：`config.yaml:12, 57, 80`（`D:/work/models/...`）；`scripts/build_desktop.py:37, 121-124`（MIRROR_FILES 把 config.yaml 原样拷进 dist）
- 根因：dist/LiveSub-Hub/config.yaml 实测与源码一致（已核对）。换机部署时三处 D 盘路径全部失效：ASR model_dir、MT model、VAD model。VAD 有 bundled 兜底（P2-2），ASR/MT 直接 ERROR/启动失败。属部署文档问题而非代码 Bug，但"开箱即用"宣称不成立。
- 触发场景：dist 目录拷贝到另一台没有 D:/work/models 的机器。
- 建议：dist 附带首次启动配置向导或相对路径 models/ 约定。

**[P2-16] `announce()` 在 windowed frozen 下向重定向日志打印 QR ASCII，无实际展示面**
- 位置：`app/main.py:350, 356-369`；`app/core/desktop.py:52-68`
- 根因：桌面模式 stdout 已重定向到 logs/app.log，QR ASCII 进日志文件（无害但无用）；`ctx.lan_ip` 用 UDP connect 8.8.8.8 探测（config.py:119-122），多网卡/VPN 环境可能选错网卡，托盘配对弹窗已提供手动选 IP 兜底（qr_dialog.py:119-126），闭环正确。
- 触发场景：多网卡/VPN 环境 UDP 探测选错网卡（托盘手动选 IP 可兜底）。
- 建议：桌面模式跳过 ASCII QR。

**[P2-17] Android `ConnectionFragment.renderStatus` 把预设列表当"设备"展示**
- 位置：`android/app/src/main/java/com/livesub/hub/ui/connection/ConnectionFragment.kt:161-164`（`"设备 ${status.presets.joinToString { it.label }}"`）
- 根因：文案 Bug：无 deviceWarning 时显示"设备 JP VTuber 游戏, FPS 英文…"，误导用户。ServerStatus 未解析 `device_used` 字段（Models.kt:8-19 无该字段）。
- 触发场景：连接页查看状态详情（无设备告警时）。
- 建议：Models 补 `deviceUsed`，文案改用它。

**[P2-18] `SubtitleWsClient.stop()` 后 `scope.launch` 在 `shutdown()` 竞态下抛 RejectedExecution**
- 位置：`android/app/src/main/java/com/livesub/hub/net/SubtitleWsClient.kt:61-71`（stop 里 `scope.launch`；shutdown 先 stop 再 `scope.cancel()`）
- 根因：stop 的 launch 与 cancel 并发时，协程 scope 已取消再 launch 会静默丢弃（SupervisorJob 取消后 launch 返回已取消 Job，不抛异常）——核对 kotlinx 1.9 行为确认**不崩溃**，仅 State(false) 事件可能丢发，UI 徽章短暂停留旧态。另 `connectOnce` 用 `CountDownLatch.await()` 阻塞 IO 线程（94-124 行），`stop()` cancel 协程时 **latch 不响应中断**（`await()` 非 `awaitInterruptibly`），靠 `socket.close` 触发 onClosed 才 countDown——若 close 失败（半开连接），该 IO 线程滞留到 OkHttp ping 超时（15s）。scope.cancel 不会强杀阻塞线程，但 daemon 池不阻进程退出。
- 触发场景：快速切换 Tab 触发 stop/start 与 shutdown 竞态；半开连接下 stop。
- 建议：latch 改 `await(20, SECONDS)` 超时兜底；stop 事件用 tryEmit。

---

## 三、协议一致性核对结论（清单第一项，逐字段）

| 项 | 服务端 | Web | Android | 结论 |
|---|---|---|---|---|
| GET /api/status | api.py:429 | app.js:238 | ApiClient.kt:34 | ✅ 一致（字段 asr_state/asr_mode/mt_ready/pipeline.preset/paused/modes/presets 全对齐，Models.kt:21-46） |
| POST /api/translate | api.py:462（text/target_lang/source_lang/preset/use_context） | app.js:295-303 | ApiClient.kt:42-63 | ✅ 一致（Android 不发 source_lang/use_context，服务端可选，兼容） |
| POST /api/asr/mode | api.py:607（202 切换 / 409 冲突 / 400 未知 / 200 noop） | app.js:224 | ApiClient.kt:66-74 | ✅ 一致（Android 显式接受 202；409 走 ApiException 被 runCatching 吞——UI 无提示，见 P1-2 关联） |
| POST /v1/chat/completions | api.py:501 | 不使用 | 不使用 | ✅ system 剥离达标（api.py:291-294 + mt_service.py:186 单 user） |
| POST /v1/audio/transcriptions | api.py:550（multipart file/translate_to/preset/language） | app.js:313-329 | DeskFragment.kt:178-195 | ✅ 一致 |
| WS /ws/subtitles | api.py:669（?token= 或 Authorization） | app.js:63-69 | SubtitleWsClient.kt:91-93 | ✅ 一致；**id 类型：服务端 int（pipeline.py:211），Web JS number，Android Long（Models.kt:58）——三端一致，无 string/int 混用** |
| 错误码 | 401/400/409/503/502 | app.js:47-58 处理 401 | ApiException(code) | ⚠️ Android 对 409/401 无差异化 UX（静默吞），见 P1-2/P1-14 |
| /download/apk 鉴权 | api.py:413-422 支持 `?token=`（require_auth:223） | index.html:32 原生 `<a href download>` + app.js:485-488 注入 token | — | ✅ 设计正确：query token 兼容原生下载，FileResponse 带 Content-Disposition: attachment（starlette responses.py:314-330），Android 浏览器直接下载不走 Blob。**但 P0-1 使 token 注入代码不执行——开启 auth_token 时下载必 401**，修复 P0-1 后此链路才通 |
| 鉴权覆盖 | 全部 14 个受保护 HTTP 路由逐一核对：status/info/qr.png/models/translate/chat/transcriptions/mode/control/preset/vad/devices/device/download 均 `Depends(require_auth)`；WS 单独校验（api.py:674） | — | — | ✅ 无遗漏。`/`、`/manifest`、`/sw.js`、`/static/*` 匿名（静态壳，可接受）；`/docs`/`/openapi.json` 默认开放（FastAPI 未关），泄漏 API 结构，建议生产关闭 |
| preset/设备名注入 | PresetManager 字典查表（config.py:165-171），无路径拼接；device 名仅作子串匹配（capture.py:114） | — | — | ✅ 无路径遍历/命令注入（subprocess 全部列表参数，无 shell=True） |

---

## 四、现有测试盲区

现有自动化资产：`scripts/phase2_api_check.py`（HTTP/WS 黑盒，需真实引擎）、`scripts/ui_selftest.py`（Qt 组件级，FakeController）、`scripts/shutdown_check.py`、`scripts/ws_capture.py`、Android JVM 单测 3 个（ProtocolTest/QrParserTest/WavEncoderTest，纯 JSON/URL/字节断言）。`tests/` 仅 3 个 WAV 资产，**无 pytest 用例**。

盲区（本次全部缺陷均落在这些盲区里）：
1. **前端 JS 从未被执行**：phase2 只测 API，ui_selftest 只测 Qt。P0-1 这种"页面一打开就崩"完全无人知晓。缺：Playwright/浏览器冒烟（加载页面→断言无 console error→WS 已连接）。
2. **并发/取消路径零覆盖**：PriorityGate 无单测（P0-2）、WS 回放竞态（P1-1）、broadcast 背压（P1-13）、退出三方竞态（P1-15）。缺：asyncio 取消时序单测 + 慢客户端模拟。
3. **Android 生命周期/权限零覆盖**：JVM 单测不触碰 Activity/Fragment/权限弹窗/旋转。P0-3/P0-4/P1-6/P1-7/P1-8 全部测不到。缺：Robolectric 或真机 instrumented + 手动清单。
4. **frozen 打包态从未回归**：所有脚本跑在开发态。dist 的 config 绝对路径（P2-15）、_MEIPASS 资源（已人工核对存在）无自动断言。缺：打包后冒烟（起 exe→/api/status→下载 APK→退出查残留进程）。
5. **鉴权开启态零覆盖**：phase2 全程免密。query token、WS 4401、APK 下载 401 路径未测。
6. **热切换失败/恢复路径**：phase2 只测成功切换 + 409；ERROR 态重试（P1-2）、启动超时未测。
7. **音频边界**：拔插设备、非 48k 采样率、无设备态（P2-4）无覆盖；VAD 强切/背压逻辑无单测（逻辑经本次人工核对边界正确：`_force_cut` 的 cut 钳位 [1, len-1]、`max_segment_frames>=2` 保证不越界）。

## 五、真机 5 分钟必测清单

**PC（Windows，frozen exe）**
1. 双击 `dist/LiveSub-Hub/LiveSub-Hub.exe`：悬浮窗出现启动提示→20s 内"已就绪"；托盘图标在。（验 P2-2/P2-15）
2. 手机浏览器扫码打开 PWA：**右上角变"已连接"、Tab 可切换**。（验 P0-1，当前版本必挂）
3. 播放一段日语/英语视频：HUD 出双语字幕，手机字幕屏同步；点手机"暂停/清空"PC 同步。（验主链路+P1-1）
4. 手机点切模型 en↔ja，切换期间 PC 再点一次：应 409/禁用，20s 后恢复 ready；**拔掉显卡驱动/改错模型路径重启→ERROR 态点当前模式能否恢复**。（验 P1-2）
5. 开 Ctrl+Alt+T 穿透→静置 10s→尝试用鼠标找回窗口；托盘"重置位置"兜底。（验 P1-9）
6. 上传一个 100MB WAV 到 /v1/audio/transcriptions，同时观察直播字幕是否停摆、内存曲线。（验 P1-3）
7. 手机 WS 连着时托盘退出：10s 内进程干净退出，任务管理器无 speech.exe/llama-server.exe 残留。（验 P1-15）
8. 拔耳机/切蓝牙输出设备：字幕流 5s 内自愈；系统静音时不死循环。（验 capture 重连）

**Android（务必 Android 15 真机）**
1. 安装 APK→首页：**底部导航三项是否被手势条遮挡**；字幕页横屏放显示器下，最后一条字幕完整可见。（验 P0-3）
2. 扫码配对→字幕屏出字；旋转横竖屏 3 次：连接不断、字幕不丢、屏幕常亮保持。（验 P1-8 旋转分支=已确认安全）
3. 切"翻译台"再切回"字幕屏"：观察 WS 闪断与列表清空。（验 P1-8 Tab 分支）
4. 录音：首次点录音→允许权限→**是否自动开始**；拒绝两次后再点→有无引导；录 3 分钟看内存；录音中按 Home 再回来。（验 P0-4/P1-5/P1-6）
5. 浏览器划词→LiveSub 翻译浮窗：旋转一次看译文是否丢；点外部关闭后快速重开；分享一篇长文进浮窗看按钮是否被挤出屏幕。（验 P1-7/P2-10）
6. 连接页手输错误地址保存→看字幕页连到哪；改回正确地址→字幕页是否立即恢复；点另一台历史服务器（不同 token）。（验 P1-14）
7. 开启 auth_token 后手机浏览器点"下载原生安卓 App"：能否直接下载。（验 P0-1 修复后的 APK 链路）
8. 第三方 OpenAI 客户端（如沉浸式翻译）指向 /v1/chat/completions 流式，中途取消 5 次→再发正常翻译请求是否还能返回。（验 P0-2）

---

## 附：核对中确认的"实现正确项"（避免误报）

- 三端 `id` 类型一致（int/number/Long），无 utterance_id 字段名分歧（客户端统一用 `id`）。
- 所有本机引擎 HTTP 客户端 `trust_env=False`：process_manager.py:206、asr_service.py:105、mt_service.py:160，共 3 处全覆盖，无遗漏。
- Haas 才传 keywords[]（asr_service.py:124-128 由 use_keywords 门控），Cohere 显式 language（config.yaml:34/42/50），mixed 才 auto。
- 热切换状态机：SWITCHING 先置位再 create_task（process_manager.py:407-409），双请求 409；失败落 ERROR 不卡 SWITCHING；VAD 残余任务在 `_enqueue_segment`（pipeline.py:207-209）被 READY 门控丢弃，不会堆积。
- 子进程全部 CREATE_NO_WINDOW（process_manager.py:36/178/272、qr_dialog.py:41）；Job Object KILL_ON_JOB_CLOSE + atexit + taskkill /T 三层回收，引擎无孤儿。
- 单实例 Mutex 句柄故意常驻（desktop.py:97-98），进程退出由 OS 回收，无泄漏问题。
- Qt 线程模型正确：backend→UI 走 Signal 队列（bridge.py:21-33），UI→backend 走 run_coroutine_threadsafe（bridge.py:47），未发现跨线程直操 UI。
- RegisterHotKey 注册/释放配对（overlay.py:885/891），MOD_NOREPEAT 防连发；多屏 DPI 由 safe_geometry 钳位（overlay.py:78-104）。
- Silero 576 帧上下文（vad.py:33/53）与 reset（47-49）正确；6s 强切窗口 RMS 谷值钳位无越界（vad.py:143-156）；队列背压丢旧（pipeline.py:179-185/214-221）正确。
- Android 旋转（MainActivity configChanges）不重建 WS/列表/常亮——核心横屏场景实现正确；QrParser 畸形输入全捕获；WavEncoder 字节级正确（有单测）。
- Release 未开混淆（isMinifyEnabled=false），无 R8 反射风险；keystore 未入 git。
- /download/apk 的 query-token + Content-Disposition 设计对 Android 浏览器兼容（修复 P0-1 后生效）。