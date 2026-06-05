# Voice Typing Engine — Win+H 语音输入 ASR 引擎

**日期:** 2026-06-05
**状态:** 设计已批准

## 概述

新增 `VoiceTypingEngine` 作为第三个 ASR 引擎（与 `iflytek` / `sapi` 并列），通过 Windows 内置的语音键入功能（Win+H）将用户语音转为文本，再送入现有的翻译/修正/TTS 管道。

## 动机

- 当前 SAPI 引擎精度有限，且使用复杂的 COM 自动化（pywin32 兼容性问题）
- Windows 语音键入（Win+H）使用最新的在线语音识别，精度更高
- 文本输入方式天然支持用户手动修正，提高翻译质量
- 绕过音频捕获/WebSocket 等复杂管道，架构更简洁

## 核心流程

```
用户点击"开始"
  → VoiceTypingEngine.start()
    → 创建 AcceptDialog（无边框置顶窗口，含可编辑文本框）
    → ctypes keybd_event 模拟 Win+H
    → Windows 语音键入面板弹出，文字打入文本框
    → QTimer 每 300ms 轮询文本变化
      → 句子分割（标点 + 停顿超时 1.5s）
        → 产生 ASRSegment
          → 复用现有翻译/修正/TTS 管道（via orchestrator._on_asr_segment()）
```

## 新增文件

### `src/asr/voice_typing_engine.py`

#### VoiceTypingEngine（实现 ASREngine 接口）

- `start()` — 创建 AcceptDialog → 延迟 300ms 模拟 Win+H → 启动轮询 → is_connected = True
- `stop()` — 关闭对话框 → 停止轮询 → is_connected = False
- `feed_audio()` — 空操作
- `process_audio()` — 空操作
- `collect_results()` — 读取对话框全文 → diff 增量 → 句子边界检测 → 产出 ASRSegment
- `set_error_callback()` — 继承自 ASREngine

**句子分割逻辑（状态机）：**
1. 新文本到达 → 追加到 `_pending_text`
2. 若包含结束标点（`. ! ?`）→ 立即切句，emit ASRSegment(is_final=True)
3. 若 `_pending_text` 非空 且 距上次新文本超过 1.5s → 停顿触发，emit ASRSegment(is_final=True)
4. ASRSegment: `text=<句子原文>`, `language="en_us"`, `is_final=True`

#### AcceptDialog（QWidget）

- 窗口属性: `FramelessWindowHint | WindowStaysOnTopHint | Tool`
- 文本框: `QPlainTextEdit` — 可编辑，获得焦点供 Win+H 输入
- 状态徽章: "监听中" / "等待语音输入..."
- 按钮: 清除 / 关闭 / 提交并重新翻译 (Ctrl+Enter) / 停止 (Esc)
- 信息栏: 已识别词数 / 已翻译句数
- 支持鼠标拖拽移动（无边框窗口）
- 与主窗口、字幕窗口并列，不阻塞

### 混合模式交互

- **自动:** 句子边界检测 → 自动触发翻译
- **手动:** 用户编辑文本后 Ctrl+Enter → 全文重新翻译
- **修正:** 编辑已翻译句子 → Ctrl+Enter → 重译并覆盖

## 修改文件

### `src/pipeline/orchestrator.py`

- `_create_asr_engine()`: 新增 `voice_typing` 分支 → 创建 `VoiceTypingEngine`
- `start()`: `voice_typing` 模式也跳过 AudioCapture（与 sapi 一致）
- 无误改动——所有后续管道逻辑复用 `_on_asr_segment()`

### `src/gui/settings_dialog.py`

- ASR 引擎下拉框新增: `"voice_typing"` — 显示 "🎙️ 语音键入 (Win+H)"

### `config/default_config.yaml`

```yaml
asr:
  engine: iflytek  # iflytek | sapi | voice_typing
  voice_typing:
    poll_interval_ms: 300
    pause_timeout_ms: 1500
    max_text_length: 5000
```

## Win+H 热键模拟

使用 `ctypes.windll.user32.keybd_event`（零额外依赖）：

```python
import ctypes
import time

VK_LWIN = 0x5B
VK_H = 0x48
KEYEVENTF_KEYUP = 0x0002

def trigger_voice_typing():
    ctypes.windll.user32.keybd_event(VK_LWIN, 0, 0, 0)
    ctypes.windll.user32.keybd_event(VK_H, 0, 0, 0)
    time.sleep(0.05)
    ctypes.windll.user32.keybd_event(VK_H, 0, KEYEVENTF_KEYUP, 0)
    ctypes.windll.user32.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)
```

备用方案: `pyautogui.hotkey('win', 'h')`（需额外依赖，仅作 fallback）。

## 边缘情况处理

| 场景 | 策略 |
|------|------|
| Win+H 不可用（系统不支持） | 启动时检测；若模拟失败则弹警告提示用户手动按 Win+H |
| 用户关闭对话框 | 等同于 stop() → 通知 orchestrator 停止 |
| 用户手动删除/编辑已翻译文本 | 不重译（追踪 `_last_committed_position`） |
| 用户修改未翻译文本 | 继续按修改后文本翻译 |
| 30秒无新文本 | 对话框状态变为"等待语音输入..." |
| 文本过长 | QPlainTextEdit 自动滚动，内存只保留最近 5000 字符 |
| 网络断开（LLM 翻译层） | 复用现有翻译层重试逻辑 |

## 与 SAPI 引擎的关系

- SAPI 引擎 **保留**，不废弃
- 三个 ASR 引擎在设置下拉框中并列: `iflytek | sapi | voice_typing`
- `voice_typing` 和 `sapi` 都跳过 AudioCapture，但 `voice_typing` 无 COM 依赖

## 测试策略

### 单元测试（`tests/test_voice_typing_engine.py`）

- 初始化: is_connected=False, dialog=None
- start/stop 生命周期
- 句子分割: 标点边界触发、停顿超时触发、多句连续
- 文本 diff: 增量正确提取，不重复
- feed_audio/process_audio 为空操作
- 错误回调功能

### 集成测试

- orchestrator 在 voice_typing 配置下正确创建引擎
- audio_capture 为 None
- ASRSegment 正确流入翻译管道

### 手动验证

- 启动 → 选择"语音键入" → 开始 → 对话框弹出
- Win+H → 说话 → 实时显示 → 字幕翻译出现
- 手动编辑文本 → Ctrl+Enter → 重译
- 关闭对话框 → 引擎停止
