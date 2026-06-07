# AI 同声传译助手 (AI Simultaneous Interpretation Assistant)

<div align="center">

🌐 **实时英语→中文同声传译** | 🎯 **AI 驱动** | ✏️ **上下文自动修正** | 🖥️ **桌面悬浮字幕** | 🔌 **多引擎可切换**

</div>

---

## 🎬 Demo 演示视频

> 📺 **Bilibili 搜索：`六零九 题目二`**（UP主：**忆慕追情**）
>
> 视频展示了 AI 同声传译助手的完整使用流程——从启动、配置 API Key、选择 ASR 引擎，到实时英译中悬浮字幕呈现。

---

## 🚀 快速上手（三分钟）

> **给没有任何技术背景的用户** — 不需要安装 Python、不需要敲命令。

### 第一步：下载并解压

从 [Releases 页面](https://github.com/xthmcyx/AI-Simultaneous-Interpretation-Assistant_609/releases) 下载最新的 `.zip` 包，解压到任意目录（桌面、D 盘、U 盘均可）。

> 如果没有现成的 Release 包，请找项目作者要一份。你也可以按照页面底部的 [构建说明](#-打包构建) 自己打一个包。

### 第二步：获取翻译 API Key（必须，免费可用）

翻译需要调用云端 AI，你需要一个 **API Key**。以下任选一个，都有免费额度：

| 推荐排序 | 服务商 | 注册地址 | 免费额度 | 5 分钟能拿到吗？ |
|----------|--------|----------|----------|:---:|
| ⭐ 首选 | **DeepSeek** | [platform.deepseek.com](https://platform.deepseek.com) | 注册送 500 万 tokens | ✅ 是 |
| ⭐ 备选 | **智谱 GLM** | [open.bigmodel.cn](https://open.bigmodel.cn) | 注册送免费额度 | ✅ 是 |
|  | OpenAI | [platform.openai.com](https://platform.openai.com) | 新用户 $5 | 需绑卡 |
|  | Anthropic | [console.anthropic.com](https://console.anthropic.com) | 无免费额度 | ❌ |

**推荐注册 DeepSeek**（国内手机号即可，2 分钟搞定）：

1. 打开 [platform.deepseek.com](https://platform.deepseek.com)，用手机号注册
2. 登录后点击左侧「API Keys」→「创建 API Key」
3. 复制那一串 `sk-` 开头的字符，备用

### 第三步：启动程序

1. 双击解压目录里的 **`AI同声传译助手.exe`**
2. 如果是 Win11，可能会弹出"Windows 已保护你的电脑"——点击「更多信息」→「仍要运行」
3. 程序启动后，点击 **⚙️ 设置** 按钮
4. 在「DeepSeek」那一栏粘贴你的 API Key（`sk-...`）
5. 点击「保存」

### 第四步：开始使用

1. 确认麦克风已插好（笔记本直接用内置麦克风）
2. 点击 **▶ 开始** 按钮
3. 播放一段英文演讲/视频，程序会自动识别并翻译
4. 翻译结果显示在窗口里，同时桌面底部会出现**悬浮字幕条**

### 常见问题（外行版）

<details>
<summary><b>Q: 点了开始按钮没反应？</b></summary>

1. 确认已填入 API Key（设置 → DeepSeek 栏）
2. 确认麦克风没有被其他程序占用
3. 看看窗口底部状态栏有没有报错提示
</details>

<details>
<summary><b>Q: 识别出英文了但翻译不出来？</b></summary>

检查网络是否正常。翻译需要联网调用 AI API。
</details>

<details>
<summary><b>Q: 悬浮字幕挡住了我视频的字幕？</b></summary>

用鼠标拖拽字幕条到任意位置即可。
</details>

<details>
<summary><b>Q: 电脑没有网还能用吗？</b></summary>

语音识别（Whisper 引擎）和语音朗读（SAPI 引擎）可以离线工作，但**翻译功能需要联网**。
</details>

<details>
<summary><b>Q: 软件打不开，弹出缺少 DLL 错误？</b></summary>

确保解压了完整的 .zip 包所有文件，不要把 .exe 单独拖出来运行。
</details>

---

## ✨ 功能特性

- **🎤 多引擎语音识别** — 4种 ASR 引擎可切换：
  - **Whisper**（本地离线，基于 faster-whisper，无需联网）
  - **科大讯飞 RTASR**（云端流式，<300ms 首字延迟）
  - **Windows SAPI**（系统内置，完全离线）
  - **Windows 语音打字**（Win+H 模拟，无需 API Key）
- **🔄 AI 智能翻译** — 多 LLM 提供商支持（OpenAI / Anthropic / DeepSeek / 智谱 GLM），流式输出，含自动故障转移
- **📺 悬浮字幕** — 半透明、始终置顶的字幕覆盖层，支持拖动、淡入动画和修正闪烁反馈
- **🔊 语音合成** — 可选 TTS 语音朗读中文翻译（Edge TTS，微软免费神经网络语音）
- **✏️ 上下文自动修正** — LLM 周期性审查前文段落，利用后续上下文自动纠正早期误识别和误译
- **🎨 暗色/亮色主题** — 现代化 PyQt6 界面，系统托盘最小化
- **⚡ 低延迟管道** — 流式处理，含延迟追踪统计
- **⌨️ 全局快捷键** — `Ctrl+Shift+H` 切换字幕，`Ctrl+Shift+T` 切换语音，`Ctrl+Shift+P` 暂停/恢复
- **📦 可打包分发** — PyInstaller 一键构建，支持离线 Whisper 本地模型目录

## 🏗️ 架构

```
麦克风/系统音频 → RingBuffer (16kHz float32)
                           │
                           ▼
          ┌─────────────────────────────────┐
          │        ASR 引擎（可切换）         │
          │  Whisper | 讯飞 | SAPI | 语音打字 │
          └─────────────────────────────────┘
                           │
              ┌────────────┴────────────┐
              ▼                         ▼
         ASRSegment                 部分文本
         (定稿片段)               (partial 回调)
              │                         │
              ▼                         ▼
        SegmentStore                  GUI 实时显示
        (滚动窗口 10段)
              │
    ┌─────────┴──────────┐
    ▼                    ▼
LLM 翻译引擎          LLM 修正器
(流式,多Provider)     (异步后台,周期扫描)
    │                    │
    ▼                    ▼
SentenceAccumulator    CorrectionMerger
(按句号分句)           (差异高亮+确认)
    │                    │
    └──────┬─────────────┘
           ▼
  ┌──────────────────┐
  │ 悬浮字幕 + TTS    │
  └──────────────────┘
```

## 🚀 快速开始

### 环境要求
- Python 3.10+
- Windows 10/11（主要支持平台；Linux/macOS 可运行但部分引擎不可用）

### 安装

```bash
# 克隆仓库
git clone https://github.com/xthmcyx/AI-Simultaneous-Interpretation-Assistant_609.git
cd AI-Simultaneous-Interpretation-Assistant_609

# 基础安装（必须）
pip install -r requirements.txt

# 本地 Whisper ASR 引擎（推荐，离线可用）
pip install faster-whisper ctranslate2

# 系统音频回环捕获（可选，用于翻译系统播放的声音）
pip install pyaudiowpatch

# Windows SAPI 语音识别（可选，系统内置无需额外安装）
pip install pywin32
```

### 配置

应用默认使用 **本地 Whisper 引擎** 进行语音识别，**DeepSeek** 进行翻译。首次使用需配置翻译 API：

1. 打开应用后点击 **⚙️ 设置**
2. 填入任意一个翻译 API Key（OpenAI / DeepSeek / 智谱 / Anthropic）
3. （可选）切换 ASR 引擎为 **讯飞** 并在设置中填入凭据，获得更好的云端识别效果
4. （可选）启用 TTS 语音朗读

也可以设置环境变量：
```bash
# 翻译 API（至少配置一个）
set OPENAI_API_KEY=sk-your-key-here
set DEEPSEEK_API_KEY=sk-your-key-here
set ZHIPU_API_KEY=your-api-key
set ANTHROPIC_API_KEY=sk-ant-your-key-here

# 讯飞 ASR（仅使用讯飞引擎时需要）
set IFLYTEK_APP_ID=your-app-id
set IFLYTEK_API_KEY=your-api-key
set IFLYTEK_API_SECRET=your-api-secret
```

### 运行

```bash
python -m src.main
```

## 📖 使用说明

| 操作 | 说明 |
|------|------|
| **选择声源** | 🎤 麦克风 或 🔊 系统音频（需要回环设备） |
| **选择 ASR 引擎** | 设置 → 音频标签页切换：Whisper（本地）/ 讯飞（云端）/ SAPI（系统）/ 语音打字（Win+H） |
| **开始** | 点击 ▶ 开始按钮，AI 开始实时翻译 |
| **字幕** | 悬浮窗口始终置顶，可拖拽到任意位置 |
| **TTS** | 点击 🔊 语音输出开启中文朗读 |
| **修正** | 自动修正早期识别/翻译错误，修正时字幕会闪烁提示 |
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
│   ├── config.py                   # 配置管理（YAML + 环境变量）
│   ├── audio/                      # 音频采集模块
│   │   ├── capture.py              # PyAudio 音频流（麦克风+系统回环）
│   │   ├── device_manager.py       # 音频设备枚举与评分
│   │   └── ring_buffer.py          # 线程安全环形缓冲区
│   ├── asr/                        # 语音识别模块
│   │   ├── engine.py               # ASR 抽象基类
│   │   ├── iflytek_engine.py       # 科大讯飞 RTASR WebSocket 引擎
│   │   ├── whisper_engine.py       # faster-whisper 本地离线引擎
│   │   ├── sapi_engine.py          # Windows SAPI COM 引擎
│   │   └── voice_typing_engine.py  # Windows 语音打字 (Win+H) 引擎
│   ├── translation/                # 翻译模块
│   │   ├── engine.py               # 翻译抽象基类
│   │   ├── llm_engine.py           # LLM 流式翻译（多Provider故障转移）
│   │   └── sentence_accumulator.py # 句子边界检测与分句
│   ├── tts/                        # 语音合成模块
│   │   ├── engine.py               # TTS 抽象基类
│   │   ├── edge_tts_engine.py      # Edge TTS 引擎
│   │   └── output_queue.py         # TTS 异步输出队列（智能去重）
│   ├── correction/                 # 自动修正模块
│   │   ├── segment_store.py        # 段落滚动存储（线程安全）
│   │   ├── corrector.py            # LLM 上下文修正引擎（异步后台）
│   │   └── merger.py               # 修正合并与高亮管理
│   ├── pipeline/                   # 管道编排
│   │   └── orchestrator.py         # 顶层生命周期协调器
│   ├── gui/                        # PyQt6 界面
│   │   ├── main_window.py          # 主窗口 + 系统托盘
│   │   ├── subtitle_overlay.py     # 悬浮字幕窗口（可拖拽、淡入动画）
│   │   ├── control_panel.py        # 控制面板（按钮、状态栏、音频电平）
│   │   ├── settings_dialog.py      # 设置对话框（4标签页）
│   │   ├── segment_display.py      # 段落历史显示
│   │   ├── status_indicator.py     # 子系统状态指示灯
│   │   ├── workers.py              # QThread 工作线程
│   │   └── styles.py               # 深色/浅色主题样式表
│   └── utils/                      # 工具模块
│       ├── logger.py               # 日志配置
│       ├── text_utils.py           # 文本处理
│       ├── timer.py                # 延迟追踪（计时统计）
│       └── resources.py            # 资源路径解析
├── config/
│   ├── default_config.yaml         # 默认配置
│   └── prompts.yaml                # LLM 提示词模板
├── tests/                          # 测试（100+ 用例）
│   ├── conftest.py
│   ├── test_asr_engine.py
│   ├── test_translation.py
│   ├── test_correction.py
│   ├── test_tts.py
│   ├── test_pipeline.py
│   ├── test_sapi_engine.py
│   └── test_voice_typing_engine.py
├── pyinstaller_hooks/              # PyInstaller 打包钩子
├── build.ps1                       # 一键构建脚本
├── ai_sia.spec                     # PyInstaller spec 文件
├── requirements.txt
├── pyproject.toml
└── README.md
```

## 🧪 运行测试

```bash
pytest tests/ -v
```

## 📝 技术栈

| 组件 | 技术 | 说明 |
|------|------|------|
| ASR | faster-whisper / 讯飞 RTASR / SAPI / Win+H | 4引擎可切换，本地+云端 |
| 翻译 | GPT-4o-mini / Claude / DeepSeek / GLM-4 | 流式输出，多Provider故障转移 |
| 修正 | LLM 上下文审查 | 后台异步运行，利用后续上下文纠正前文 |
| TTS | Edge TTS | 微软免费神经网络语音，中文多音色 |
| GUI | PyQt6 | 深色/浅色主题，悬浮字幕，系统托盘 |
| 音频 | PyAudio / WASAPI | 麦克风+系统音频回环捕获 |
| 打包 | PyInstaller | 一键构建 exe 安装包 |

## 🗺️ 路线图

以下功能计划在后续版本实现：

- [ ] **词级 ASR 确认** — LocalAgreement 策略，连续一致才确认，减少误识别
- [ ] **终版句末润色** — 用完整上下文替换流式翻译中的碎片化表达
- [ ] **CLI 无头模式** — 不启动 GUI 的纯命令行模式，适合服务器/嵌入场景
- [ ] **说话人分离** — 多人会议场景下的说话人标注
- [ ] **离线翻译** — 本地翻译模型作为无网络后备方案
- [ ] **结果导出** — 保存翻译记录为 SRT 字幕 / TXT / Markdown
- [ ] **状态指示灯集成** — 主窗口显示各子系统运行状态

## ⚠️ 注意事项

1. **API 费用**：翻译功能调用 LLM API 会产生费用。推荐使用 deepseek-chat 控制成本。讯飞 ASR 按量计费，免费额度详见 xfyun.cn。
2. **离线使用**：若完全不使用云服务，选择 Whisper（本地 ASR），翻译则需配置至少一个 API Key。纯离线翻译将在后续版本支持。
3. **系统音频捕获**：需要 WASAPI 回环设备（Windows）或虚拟音频设备。
4. **Whisper 模型下载**：首次使用 Whisper 引擎可能自动下载模型文件（~465MB small / ~1.5GB medium）。也可将模型提前放入 `<exe_dir>/models/` 目录。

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
pip install faster-whisper ctranslate2  # 可选，本地Whisper

# 3. 构建
pyinstaller --clean ai_sia.spec

# 4. 输出在 dist/ 目录下
```

### 打包注意事项

| 事项 | 说明 |
|------|------|
| **Whisper 模型** | `faster-whisper` 的模型文件（~465MB `small`/~1.5GB `medium`）不会打包进 exe，程序优先使用 `<exe_dir>/models/` 下的本地模型，缺失时自动下载到 `HF_HOME` |
| **SSL 证书** | 程序会自动合并 Windows 系统根证书 + certifi，若用户环境特殊可设 `SSL_CERT_FILE` 环境变量 |
| **Qt 插件** | spec 文件已将 `platforms/`、`styles/`、`tls/` 等 Qt6 插件目录打包，确保双击 exe 不出"找不到平台插件"错误 |
| **asyncio** | 运行时钩子自动在 Windows 上启用 `ProactorEventLoop`，避免 edge-tts 子进程崩溃 |
| **pywin32** | 仅在使用 Windows SAPI 语音识别时需要，打包时自动检测并包含 |

### 分发建议

推荐分发 **压缩包**（`dist/AI同声传译助手-v1.0.0.zip`），用户解压后即可运行：

1. 解压到任意目录
2. 双击 `AI同声传译助手.exe` 启动
3. 首次启动在设置中配置翻译 API Key
4. （可选）配置讯飞 ASR 凭据获得更好的云端识别效果
5. （可选）在 `models/` 目录放入 Whisper 模型文件实现完全离线 ASR
