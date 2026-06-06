# AI 同声传译助手 (AI Simultaneous Interpretation Assistant)

<div align="center">

🌐 **实时英语→中文同声传译** | 🎯 **AI 驱动** | ✏️ **自动修正** | 🖥️ **桌面悬浮字幕**

</div>

## ✨ 功能特性

- **🎤 实时语音识别** — 基于科大讯飞(RTASR)的流式 ASR，<300ms 首字延迟，支持英/中识别
- **🔄 AI 智能翻译** — 使用 GPT-4o / Claude 进行流式英译中，保持口语化自然流畅
- **📺 悬浮字幕** — 半透明、始终置顶的字幕覆盖层，边看视频边看翻译
- **🔊 语音输出** — 可选 TTS 语音朗读中文翻译（Edge TTS，免费高音质）
- **✏️ 自动修正** — 三级自我修正机制：
  - 1️⃣ 词级：LocalAgreement-2 策略，连续两次一致才确认
  - 2️⃣ 句级：LLM 周期审查上下文，自动纠正误识别/误翻译
  - 3️⃣ 终版：句末润色，用完整语境替换流式翻译
- **🎨 暗色/亮色主题** — 现代化 PyQt6 界面
- **⚡ 低延迟** — 流式处理管道，目标 <3s 端到端延迟
- **⌨️ 全局快捷键** — `Ctrl+Shift+H` 切换字幕，`Ctrl+Shift+T` 切换语音

## 🏗️ 架构

```
麦克风/系统音频 → RingBuffer → 流式 ASR (iFlytek RTASR)
                                          │
                  ┌───────────────────────┘
                  ▼
          段落存储 (滚动窗口)
                  │
        ┌─────────┴──────────┐
        ▼                    ▼
  LLM 翻译引擎          LLM 修正器
  (OpenAI/Anthropic)    (异步后台)
        │                    │
        ▼                    ▼
  句子累积器            修正合并器
        │                    │
        └─────────┬──────────┘
                  ▼
       ┌──────────────────┐
       │ 悬浮字幕 + TTS   │
       └──────────────────┘
```

## 🚀 快速开始

### 环境要求
- Python 3.10+
- Windows 10/11（Linux/macOS 也可运行，音频捕获方式不同）

### 安装

```bash
# 克隆仓库
git clone https://github.com/xthmcyx/AI-Simultaneous-Interpretation-Assistant_609.git
cd AI-Simultaneous-Interpretation-Assistant_609

# 安装依赖
pip install -r requirements.txt

# 系统音频捕获需要（可选）
pip install pyaudiowpatch
```

### 配置

1. 打开应用后点击 **⚙️ 设置 Settings**
2. 填入 OpenAI API Key（或 DeepSeek / 智谱 / Anthropic API Key 作为翻译提供商）
3. 填入**讯飞 iFlytek** ASR 凭据（App ID、API Key、API Secret，从 [讯飞开放平台控制台](https://console.xfyun.cn/app/myapp) 获取，创建"实时语音转写"应用）
4. 选择 ASR 语言（en_us 为英语，zh_cn 为中文）

或者设置环境变量：
```bash
set OPENAI_API_KEY=sk-your-key-here
set OPENAI_BASE_URL=https://api.openai.com/v1
set IFLYTEK_APP_ID=your-app-id
set IFLYTEK_API_KEY=your-api-key
set IFLYTEK_API_SECRET=your-api-secret
```

### 运行

```bash
cd AI-Simultaneous-Interpretation-Assistant_609
python -m src.main
```

## 📖 使用说明

| 操作 | 说明 |
|------|------|
| **选择声源** | 🎤 麦克风 或 🔊 系统音频 |
| **开始** | 点击 ▶ 开始按钮，AI 开始实时翻译 |
| **字幕** | 悬浮窗口始终置顶，可拖拽到任意位置 |
| **TTS** | 点击 🔊 语音输出开启中文朗读 |
| **修正** | 自动修正早期错误，修正时字幕会闪烁提示 |
| **暂停** | 点击 ⏸ 暂停，恢复时继续上下文 |
| **最小化** | 关闭窗口自动最小化到系统托盘 |

## ⌨️ 快捷键

| 快捷键 | 功能 |
|--------|------|
| `Ctrl+Shift+H` | 切换字幕显示/隐藏 |
| `Ctrl+Shift+T` | 切换语音输出开关 |
| `Ctrl+Shift+P` | 暂停/恢复翻译 |

## 📁 项目结构

```
├── src/
│   ├── main.py                     # 应用入口
│   ├── config.py                   # 配置管理
│   ├── audio/                      # 音频采集模块
│   │   ├── capture.py              # PyAudio 音频流
│   │   ├── device_manager.py       # 设备枚举
│   │   └── ring_buffer.py          # 环形缓冲区
│   ├── asr/                        # 语音识别模块
│   │   ├── engine.py               # ASR 抽象基类
│   │   └── iflytek_engine.py       # 讯飞 RTASR WebSocket 引擎
│   ├── translation/                # 翻译模块
│   │   ├── engine.py               # 翻译抽象基类
│   │   ├── llm_engine.py           # LLM 流式翻译
│   │   └── sentence_accumulator.py # 句子累积器
│   ├── tts/                        # 语音合成模块
│   │   ├── engine.py               # TTS 抽象基类
│   │   ├── edge_tts_engine.py      # Edge TTS 引擎
│   │   └── output_queue.py         # TTS 输出队列
│   ├── correction/                 # 自动修正模块
│   │   ├── segment_store.py        # 段落滚动存储
│   │   ├── corrector.py            # LLM 修正引擎
│   │   └── merger.py               # 修正合并器
│   ├── pipeline/                   # 管道编排
│   │   └── orchestrator.py         # 顶层协调器
│   ├── gui/                        # PyQt6 界面
│   │   ├── main_window.py          # 主窗口
│   │   ├── subtitle_overlay.py     # 悬浮字幕
│   │   ├── control_panel.py        # 控制面板
│   │   ├── settings_dialog.py      # 设置对话框
│   │   ├── segment_display.py      # 段落历史
│   │   ├── status_indicator.py     # 状态指示器
│   │   ├── workers.py              # QThread 工作线程
│   │   └── styles.py               # 主题样式
│   └── utils/                      # 工具模块
│       ├── logger.py
│       ├── text_utils.py
│       └── timer.py
├── config/
│   ├── default_config.yaml         # 默认配置
│   └── prompts.yaml                # LLM 提示词
├── tests/                          # 测试
├── requirements.txt
└── README.md
```

## 🧪 运行测试

```bash
pytest tests/ -v
```

## 📝 技术栈

| 组件 | 技术 | 说明 |
|------|------|------|
| ASR | 讯飞 RTASR | WebSocket 流式实时识别 |
| VAD | 讯飞服务端 VAD | 自动静音检测断句 |
| 翻译 | GPT-4o-mini / DeepSeek / GLM-4 | 流式输出，口语化翻译 |
| TTS | Edge TTS | 免费微软神经网络语音 |
| GUI | PyQt6 | 原生桌面窗口，悬浮字幕 |
| 音频 | PyAudio / WASAPI | 麦克风+系统音频捕获 |

## ⚠️ 注意事项

1. **API 费用**：翻译功能调用 LLM API 会产生费用。推荐使用 gpt-4o-mini 控制成本。讯飞 ASR 按量计费，免费额度详见 xfyun.cn。
2. **网络要求**：依赖云 API（ASR+翻译+TTS），需要稳定的网络连接。
3. **系统音频**：捕获系统音频需要 WASAPI 回环设备（Windows）或虚拟音频设备。

## 📄 许可证

MIT License

---

<div align="center">
Made with ❤️ by xthmcyx
</div>

## 📦 打包为可分发程序

### 一键构建

```powershell
# 标准构建（包含 faster-whisper 本地识别）
.\build.ps1

# 清理旧产物后构建
.\build.ps1 -Clean

# 跳过 whisper（减小包体积，仅使用讯飞在线 ASR）
.\build.ps1 -SkipWhisper

# 同时生成 NSIS 安装包（需要安装 NSIS）
.\build.ps1 -WithInstaller
```

### 构建产物

构建完成后在 `dist/AI同声传译助手/` 目录下：

```
AI同声传译助手/
├── AI同声传译助手.exe   ← 主程序（双击运行）
├── 启动.bat              ← 快速启动脚本（带提示）
├── 使用说明.txt          ← 用户配置指南
├── config/
│   ├── default_config.yaml
│   └── prompts.yaml
├── logs/
└── README.md
```

### 手动打包

```bash
# 1. 安装 PyInstaller
pip install pyinstaller

# 2. 安装项目依赖
pip install -r requirements.txt

# 3. 构建
pyinstaller --clean ai_sia.spec

# 4. 输出在 dist/ 目录下
```

### 打包注意事项

| 事项 | 说明 |
|------|------|
| **Whisper 模型** | `faster-whisper` 的模型文件（~1.5GB `small`/~5GB `medium`）不会打包进 exe，用户首次使用时自动下载到 `HF_HOME` |
| **SSL 证书** | 程序会自动合并 Windows 系统根证书 + certifi，若用户环境特殊可设 `SSL_CERT_FILE` 环境变量 |
| **Qt 插件** | spec 文件已将 `platforms/`、`styles/`、`tls/` 等 Qt6 插件目录打包，确保双击 exe 不出"找不到平台插件"错误 |
| **asyncio** | 运行时钩子自动在 Windows 上启用 `ProactorEventLoop`，避免 edge-tts 子进程崩溃 |
| **pywin32** | 仅在使用 Windows SAPI 语音识别时需要，打包时自动检测并包含 |

### 分发建议

推荐分发 **压缩包**（`dist/AI同声传译助手-v1.0.0.zip`），用户解压后即可运行：

1. 解压到任意目录
2. 双击 `AI同声传译助手.exe` 启动
3. 首次启动在设置中配置 API Key
4. （可选）配置讯飞 ASR 凭据获得更好的识别效果
