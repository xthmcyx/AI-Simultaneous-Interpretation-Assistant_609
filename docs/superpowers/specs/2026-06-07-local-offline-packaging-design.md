# 资源本地化打包方案 — 设计规范

**日期**: 2026-06-07  
**状态**: 设计定稿  
**关联**: [[2025-06-05-sapi-asr-engine-design]] [[2026-06-05-unified-asr-interface-design]] [[2026-06-05-voice-typing-engine-design]]

---

## 一、目标

将 AI 同声传译助手打造成**绿色便携版 .zip 包**——用户解压后双击即可运行。翻译保持云端高质量 LLM，其余组件最大程度本地化，减少网络中断的影响。

## 二、核心策略：最小化网络依赖

```
组件              当前方案                  →  新方案                    网络需求
────────────────────────────────────────────────────────────────────────────
ASR ─ Whisper     本地 faster-whisper       →  保持，模型预置 models/      离线 ✅
ASR ─ SAPI        Windows 系统内置           →  保持                       离线 ✅
ASR ─ 语音打字     Win+H 系统内置             →  保持                       离线 ✅
ASR ─ 讯飞        云端 WebSocket             →  保持（按需）                网络 ☁️
翻译               云端 LLM API              →  保持                       网络 ☁️
修正               云端 LLM（复用翻译客户端）   →  保持                       网络 ☁️
TTS ─ SAPI        无                        →  **新增** Windows 本地引擎    离线 ✅
TTS ─ Edge        在线 Edge TTS             →  保持（高质量选项）           网络 ☁️
SSL 证书           预置 certifi               →  保持                       离线 ✅
```

### 断网时的完整可用链路

```
英文语音 → Whisper 本地识别 → 英文字幕显示 + SAPI 中文朗读
```

虽然没有 AI 翻译，但英文原文识别 + 中文朗读已能帮助用户理解大部分内容。

## 三、新增：SAPI 本地 TTS 引擎

### 3.1 文件

`src/tts/sapi_tts_engine.py` — 新建

### 3.2 接口

实现 `TTSEngine`（`src/tts/engine.py`）的抽象接口，与 `EdgeTTSEngine` 对等：

```python
class SAPITTSEngine(TTSEngine):
    def __init__(self, voice: str = "", rate: int = 0, volume: int = 100):
        ...

    async def speak(self, text: str):
        ...

    def stop(self):
        ...

    async def list_voices(self) -> list[dict]:
        ...
```

### 3.3 实现要点

- 使用 `win32com.client` 调用 Windows SAPI COM 接口（`SAPI.SpVoice`）
- `speak()` 在独立线程中运行（COM 要求 STA 线程模型），用 `asyncio.to_thread` 桥接
- `stop()` 调用 `SpVoice.Pause()` + `SpVoice.Skip()` 中断当前播放
- 默认使用系统首选中文语音；若有 `voice` 参数则按名称匹配
- **零模型文件、零体积增长**——Windows 系统自带

### 3.4 错误处理

- `pywin32` 未安装 → 启动时日志警告，该引擎不可用
- 非 Windows 平台 → 引擎初始化时抛出 `RuntimeError("SAPI TTS is Windows-only")`
- 无可用的中文语音 → 降级到任意系统语音，若也没有则报错

## 四、TTS 双引擎架构

### 4.1 配置扩展

`config/default_config.yaml` 中 `tts` 块新增字段：

```yaml
tts:
  enabled: false
  engine: sapi           # 新增: sapi | edge_tts
  voice: ""              # 空字符串 = 系统默认语音
  rate: "+0%"            # SAPI 忽略此字段（用整数 rate）
  volume: "+0%"
```

`src/config.py` 新增属性：

```python
@property
def tts_engine_type(self) -> str:
    return self.get("tts.engine", "sapi")
```

### 4.2 Orchestrator 引擎选择

`src/pipeline/orchestrator.py` `start()` 方法中，步骤 4 改为：

```python
# 4. Initialize TTS if enabled
if self._tts_enabled:
    tts_type = config.tts_engine_type
    if tts_type == "sapi":
        self.tts_engine = SAPITTSEngine(voice=config.tts_voice)
    else:
        self.tts_engine = EdgeTTSEngine(
            voice=config.tts_voice or "zh-CN-XiaoxiaoNeural",
        )
    self.tts_queue = TTSOutputQueue(self.tts_engine, max_queue_size=5)
```

### 4.3 GUI 改动

`src/gui/settings_dialog.py` 的 TTS 标签页增加：

```python
self.tts_engine_combo = QComboBox()
self.tts_engine_combo.addItems([
    "sapi",         # 本地 SAPI（离线）
    "edge_tts",     # Edge TTS 在线（高质量）
])
```

控制面板不变——TTS 开关依旧是同一个按钮。

## 五、构建脚本：双版本输出

### 5.1 参数

`build.ps1` 已有 `-WhisperModel` 参数。在此基础上增加批量构建模式：

```powershell
# 单版本构建
.\build.ps1 -WhisperModel base -Clean

# 批量双版本构建（新增）
.\build.ps1 -AllVariants -Clean
```

### 5.2 产出物

| 版本 | 模型 | 模型大小 | 预估包大小 | 目标用户 |
|------|------|---------|-----------|---------|
| **轻量版** | base | ~145MB | ~250MB | 日常英语、快速下载 |
| **标准版** | small | ~465MB | ~600MB | 技术会议、高准确率 |

### 5.3 发布目录结构（不变）

```
AI同声传译助手-v1.1.0/
├── AI同声传译助手.exe
├── config/
│   ├── default_config.yaml
│   └── prompts.yaml
├── models/
│   └── faster-whisper-{base|small}/
│       ├── model.bin
│       ├── config.json
│       └── tokenizer.json
├── ssl/
│   └── cacert.pem
├── logs/
├── 启动.bat
├── 使用说明.txt
└── README.md
```

### 5.4 使用说明更新

'使用说明.txt' 中新增 SAPI TTS 的说明段落：

```
【语音合成 (TTS)】
  本地 SAPI（默认）: 离线可用，使用 Windows 系统自带语音
  Edge TTS 在线:     高质量神经网络语音，需要网络连接
  设置中切换: 齿轮图标 → 语音设置 → TTS Engine
```

## 六、涉及文件完整清单

| 操作 | 文件 | 说明 |
|------|------|------|
| 🆕 新增 | `src/tts/sapi_tts_engine.py` | Windows SAPI COM TTS 引擎 |
| ✏️ 修改 | `src/tts/engine.py` | 确认接口兼容（审查，可能无需改动） |
| ✏️ 修改 | `src/pipeline/orchestrator.py` | TTS 引擎按配置选择 |
| ✏️ 修改 | `src/gui/settings_dialog.py` | TTS 标签页增加引擎选择 |
| ✏️ 修改 | `src/config.py` | 新增 `tts_engine_type` property |
| ✏️ 修改 | `config/default_config.yaml` | tts 块增加 engine 字段 |
| ✏️ 修改 | `build.ps1` | 双模型变体输出、使用说明更新 |
| ✏️ 修改 | `requirements.txt` | pywin32 标注为必需（Windows） |
| — 不变 | 其余所有文件 | 修正模块、翻译模块、ASR 模块均不修改 |

## 七、离线能力矩阵（打包后）

```
功能                                   完全离线    备注
────────────────────────────────────────────────────────────
🎤 Whisper 语音识别                    ✅         模型预置
🎤 SAPI 语音识别                       ✅         Windows 内置
🎤 Win+H 语音打字                      ✅         Windows 内置
🔊 SAPI TTS 语音合成                   ✅         Windows 内置
📺 悬浮字幕                             ✅         纯本地
🎨 GUI 界面                             ✅         纯本地
🔄 AI 翻译                              ❌        需要 LLM API
✏️ 自动修正                             ❌        需要 LLM API
🔊 Edge TTS 高质量语音                  ❌        需要网络
🎤 讯飞 ASR                             ❌        需要网络
```

## 八、测试要点

1. **SAPI TTS 单元测试** — 接口实现、语音枚举、错误处理、stop 中断
2. **Orchestrator TTS 选择** — 验证 `sapi` 和 `edge_tts` 配置下创建正确引擎
3. **设置持久化** — TTS engine 选项保存到 `~/.ai_sia_config.yaml`，重启后保持
4. **端到端** — Whisper ASR + SAPI TTS 在完全断网环境下的完整链路
5. **模型预置验证** — 解压后 models/ 目录文件完整性检查
