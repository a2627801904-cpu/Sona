# LiveSub-Hub UI/UX 深度优化交付报告

- 日期：2026-12-10
- 范围：PC 悬浮窗悬停收回 Bug 根治 + 双端去"AI 味"重构 + 全套回归 + 桌面端重打包验收
- 产物：`dist/LiveSub-Hub/LiveSub-Hub.exe`（16.5 MiB，全新构建）；APK 硬链接同步保持 MD5 `47c2c60100ea43805fadde6ba9e91989`

---

## 一、PC 悬浮窗 Bug 根治（app/ui/overlay.py）

**三层防收回保护全部落地：**
1. **活动交互锁 `is_interacting()`**：任一为真即锁定工具栏、禁止淡出——`QApplication.activePopupWidget()`、任意 `_Combo.view().isVisible()`、设置浮层/二维码弹窗打开、任意 `QSlider.isSliderDown()`、拖动/缩放中、`QCursor.pos()` 落在悬浮窗/展开弹窗矩形内；另加 `GetCursorPos` 物理光标双保险。`_check_idle` 淡出前同样检查。
2. **移出防抖**：`leaveEvent` 只启动 350ms 单次 `QTimer`；触发时复核 `is_interacting()` 与光标位置，仍在交互区则续期监视；`enterEvent` 立即 `stop()`。
3. **hidePopup 联动**：自定义 `_Combo.hidePopup()` 与 `SettingsPopover.hideEvent` 结束后重新调度防抖检查，选完项不闪断。

**新增防回归实测用例（scripts/ui_selftest.py）**：展开模式下拉→手动触发 leaveEvent→等待超过防抖时间→断言工具栏仍可见且 `is_interacting()=True`→选择 en 项成功到达后端→关闭后正常收起；设置浮层同样验证。连跑 3 次 29/29 稳定全绿。

## 二、PC 悬浮窗去 AI 味重构

- **主胶囊栏（34px）**：状态点（监听绿/暂停灰/切换琥珀/错误红）+ 暂停/恢复 + ASR 模式紧凑下拉（日语/英语/混说短标签，error 可重试、switching 禁用）+ 预设下拉 + 设置按钮 + 穿透开关。
- **设置浮层（Qt.Popup）**：底框透明度 0-85%、字号 14-40、VAD、显示模式、行数、音频设备、手机配对入口；打开即锁定不收起。
- **视觉**：炭黑 `rgba(16,18,22,224)` + 1px `rgba(255,255,255,0.10)` 描边，无渐变/发光/Emoji；字幕原文淡灰微青小字、译文高对比白色粗体，行距+句间呼吸感，QPainterPath 硬描边与 0% 浮空保留（渲染截图已核）。

## 三、Web 前端重构（index.html / style.css / app.js）

- **视觉规范**：OLED `#090A0C` / 容器 `#121418` / 悬浮 `#1A1D23` / 分割线 8% 白；系统无衬线栈 + 等宽 tabular-nums；唯一强调色 `#3B82F6`（主按钮白底黑字）；全部图标为 16px 内联 SVG（12 处）；程序化校验 0 渐变、0 box-shadow、0 Emoji。
- **三页动线**：顶部单行状态头 + 底部固定 Tab 栏（桌面 860px 居中）；字幕页 90% 视口无框字幕流（细底线分隔、译文渐显、横屏自动压缩顶栏放大字号）+ 单行工具条（模式分段/预设/显示模式/A-/A+/暂停/常亮/清屏）+ 干净空态（脉冲点+等待语音输入）；翻译页类 DeepL（中/英/日分段+预设、无边框输入区+字数/清空/翻译、Ctrl+Enter、复制+耗时小标、紧凑录音/上传条、折叠历史可回填）；连接页系统设置分组（地址/口令/保存、APK 下载条仅 apk_available 时出现、运行状态、快捷键）。
- **逻辑**：401 改页面内模态框（保留单飞防重入+单次重试）；alert 全改底部 Toast；上滑回看不强拉+「回到最新」胶囊（新字幕 fresh 提示、点击丝滑滚底）；切模型即时 busy 反馈+防连点+error 重试当前模式。
- **安全逻辑 100% 保留并复测**：39 个 el.* 与 HTML id 全对齐、session_id 重启清屏、token 读后 replaceState 擦除、/download/apk query-token 安卓直下、sw.js 禁缓存规则（v4）。
- **浏览器实测**（Playwright 412px 手机视口三页截图核验）：深色生效、无裁切重叠、无乱码、控制台无 JS 错误（仅静态预览无后端的预期 404/WS 重连）。

## 四、额外根修：引擎子进程环境块超限（本轮验收中发现）

- 现象：llama-server 启动即 0xC0000374 堆损坏。二分定位：**继承环境块 49720 字符 > Windows 32767 上限**（宿主注入的 33KB base64 变量），与 UI 改动无关。
- 修复：`process_manager._child_env()` 超限时按体积丢弃非必需变量（保住 SYSTEMROOT/PATH/TEMP/SPEECH_MODEL_DIR/CUDA 等），三处子进程启动统一走它；新增 tests/test_child_env.py 4 项回归。真实用户双击启动不受影响，此修复防御任何超大环境启动器。

## 五、测试与验收（全绿）

| 套件 | 结果 |
|---|---|
| PC pytest（含新增 child_env 4 项） | **49 passed** |
| Web 冒烟 web_smoke.mjs（重写，覆盖 Toast/Modal/滚动胶囊/分段/error 重试/Ctrl+Enter/sw 策略/样式禁令） | **46 PASS** |
| ui_selftest.py（含新增下拉防收回实测） | **29/29 ×3 次稳定** |
| release_acceptance.py（frozen exe 实测） | **19/19**：auth 双态 APK MD5 一致、WS 鉴权、活跃 WS 下关窗 **1.41s** 干净退出、进程/端口/显存零残留 |

## 六、遗留说明

- Android 端本轮未改动（上轮修复保持），APK 未重打（MD5 与上轮一致）。
- 设置浮层字号滑块为新增能力，持久化到 ui_state.json（原子写）。