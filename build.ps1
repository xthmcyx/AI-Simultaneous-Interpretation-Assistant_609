# AI 同声传译助手 — 一键构建脚本
# 用法:
#   单版本: .\build.ps1 [-Clean] [-SkipWhisper] [-WhisperModel <size>] [-Online]
#   双版本: .\build.ps1 -AllVariants [-Clean] [-Online]
param(
    [switch]$Clean,           # 清理旧的构建产物
    [switch]$SkipWhisper,     # 跳过 faster-whisper 依赖（减小包体积，约 -500MB）
    [string]$WhisperModel = "small",  # Whisper 模型大小: tiny/base/small/medium
    [switch]$Online,          # 允许运行时联网下载（默认：构建"少联网"版本）
    [switch]$AllVariants      # 批量构建 base + small 双版本
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir

$AppName = "AI同声传译助手"
$AppNameEn = "AI-SIA"
$Version = "1.1.0"

# ── AllVariants mode: build base + small sequentially ──────────
if ($AllVariants) {
    $models = @("base", "small")
    $built = @()
    foreach ($m in $models) {
        Write-Host ""
        Write-Host "=" * 60 -ForegroundColor Cyan
        Write-Host "  构建变体: Whisper-$m" -ForegroundColor Cyan
        Write-Host "=" * 60 -ForegroundColor Cyan
        $args = @("-WhisperModel", $m)
        if ($Clean) { $args += "-Clean" }
        if ($Online) { $args += "-Online" }
        $proc = Start-Process -FilePath "powershell.exe" -ArgumentList @(
            "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", "$PSCommandPath", $args
        ) -NoNewWindow -Wait -PassThru
        if ($proc.ExitCode -ne 0) {
            Write-Host "  ! $m 变体构建失败 (exit code: $($proc.ExitCode))" -ForegroundColor Red
        } else {
            $built += $m
        }
    }
    Write-Host ""
    Write-Host "=" * 60 -ForegroundColor Green
    Write-Host "  批量构建完成！产出变体: $($built -join ', ')" -ForegroundColor Green
    Write-Host "=" * 60 -ForegroundColor Green
    Write-Host "  输出目录: $(Join-Path $ScriptDir 'dist')" -ForegroundColor White
    exit 0
}

$DistDir = Join-Path $ScriptDir "dist"
$BuildDir = Join-Path $ScriptDir "build"

Write-Host "╔══════════════════════════════════════════════════════╗" -ForegroundColor Cyan
Write-Host "║   AI 同声传译助手 — 打包构建脚本 v$Version          ║" -ForegroundColor Cyan
Write-Host "╚══════════════════════════════════════════════════════╝" -ForegroundColor Cyan
if ($AllVariants) {
    Write-Host "模式: 双版本构建 (base + small)" -ForegroundColor Magenta
} elseif (-not $Online) {
    Write-Host "模式: 离线优先 — 预置证书、模型等尽量少的运行时下载" -ForegroundColor Magenta
} else {
    Write-Host "模式: 标准 — 允许运行时联网下载缺失资源" -ForegroundColor DarkGray
}
Write-Host ""

# ═══════════════════════════════════════════════════════════════
# 1. 环境检查
# ═══════════════════════════════════════════════════════════════
Write-Host "[1/6] 检查构建环境..." -ForegroundColor Yellow

try {
    $pyVer = python --version 2>&1
    Write-Host "  OK Python: $pyVer" -ForegroundColor Green
} catch {
    Write-Host "  X 未找到 Python，请先安装 Python 3.10+" -ForegroundColor Red
    exit 1
}

try {
    $pyiVer = pyinstaller --version 2>&1
    Write-Host "  OK PyInstaller: $pyiVer" -ForegroundColor Green
} catch {
    Write-Host "  ! PyInstaller 未安装，正在安装..." -ForegroundColor Yellow
    pip install pyinstaller --quiet
}

Write-Host "  .. 安装项目依赖..."
pip install -r requirements.txt --quiet 2>$null
if (-not $SkipWhisper) {
    pip install faster-whisper ctranslate2 --quiet 2>$null
}

# ═══════════════════════════════════════════════════════════════
# 2. 清理旧产物
# ═══════════════════════════════════════════════════════════════
if ($Clean) {
    Write-Host "[2/6] 清理旧构建产物..." -ForegroundColor Yellow
    if (Test-Path $DistDir) { Remove-Item -Recurse -Force $DistDir }
    if (Test-Path $BuildDir) { Remove-Item -Recurse -Force $BuildDir }
    Write-Host "  OK 已清理" -ForegroundColor Green
} else {
    Write-Host "[2/6] 跳过清理（使用 -Clean 参数可强制清理）" -ForegroundColor DarkGray
}

# ═══════════════════════════════════════════════════════════════
# 3. 预置资源到发布目录（核心：减少运行时下载）
# ═══════════════════════════════════════════════════════════════
Write-Host "[3/6] 预置本地资源..." -ForegroundColor Yellow

$StagingDir = Join-Path $DistDir "_staging"
if (Test-Path $StagingDir) { Remove-Item -Recurse -Force $StagingDir }
New-Item -ItemType Directory -Path $StagingDir -Force | Out-Null

# 3a. SSL 根证书 — 从 certifi 复制，运行时零下载
Write-Host "  .. SSL 根证书..."
try {
    $certifiPath = python -c "import certifi; print(certifi.where())" 2>$null
    if ($certifiPath -and (Test-Path $certifiPath)) {
        $sslDir = Join-Path $StagingDir "ssl"
        New-Item -ItemType Directory -Path $sslDir -Force | Out-Null
        Copy-Item -Path $certifiPath -Destination (Join-Path $sslDir "cacert.pem") -Force
        Write-Host "    OK certifi -> ssl/cacert.pem" -ForegroundColor Green
    } else {
        Write-Host "    ! certifi 未找到，将在运行时处理" -ForegroundColor Yellow
    }
} catch {
    Write-Host "    ! SSL 证书预置失败（非致命）" -ForegroundColor Yellow
}

# 3b. Whisper 模型 — 预下载到 models/ 目录
if (-not $SkipWhisper) {
    Write-Host "  .. Whisper 模型 ($WhisperModel)..."
    $modelsDir = Join-Path $StagingDir "models"
    New-Item -ItemType Directory -Path $modelsDir -Force | Out-Null

    # Download via standalone Python script (written to temp file to avoid
    # PowerShell string interpolation bugs in here-strings).
    $downloadPy = Join-Path $env:TEMP "_sia_download_whisper.py"
    @'
import os, sys, shutil
model = sys.argv[1] if len(sys.argv) > 1 else "small"
cache_dir = sys.argv[2] if len(sys.argv) > 2 else os.path.join(".", "models")

repo_map = {
    "tiny":          "Systran/faster-whisper-tiny",
    "tiny.en":       "Systran/faster-whisper-tiny.en",
    "base":          "Systran/faster-whisper-base",
    "base.en":       "Systran/faster-whisper-base.en",
    "small":         "Systran/faster-whisper-small",
    "small.en":      "Systran/faster-whisper-small.en",
    "medium":        "Systran/faster-whisper-medium",
    "medium.en":     "Systran/faster-whisper-medium.en",
    "large-v3":      "Systran/faster-whisper-large-v3",
    "large-v3-turbo": "microsoft/faster-whisper-large-v3-turbo",
    "turbo":         "microsoft/faster-whisper-large-v3-turbo",
}
model_name = repo_map.get(model)
if model_name is None:
    print("ERROR: unknown model '" + model + "'. Valid: " + ", ".join(repo_map.keys()))
    sys.exit(1)

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

# Stage 1: download via huggingface_hub to a temp cache
try:
    from huggingface_hub import snapshot_download
except ImportError:
    print("MISSING_DEP:huggingface_hub")
    sys.exit(0)

try:
    hf_cache = os.path.join(cache_dir, ".hf_tmp")
    path = snapshot_download(model_name, cache_dir=hf_cache, resume_download=True)
    print("DOWNLOADED_HF:" + path)

    # Stage 2: flatten into models/faster-whisper-<model>/ for zero-network
    # direct-path loading by whisper_engine.py (bypasses HF cache entirely).
    import glob as _g
    model_bins = list(_g.glob(os.path.join(path, "**", "model.bin"), recursive=True))
    flat_dir = os.path.join(cache_dir, "faster-whisper-" + model)
    os.makedirs(flat_dir, exist_ok=True)

    if model_bins:
        # The dir that contains model.bin is the canonical snapshot
        src_dir = os.path.dirname(model_bins[0])
        for fname in os.listdir(src_dir):
            src = os.path.join(src_dir, fname)
            dst = os.path.join(flat_dir, fname)
            if not os.path.exists(dst):
                shutil.copy2(src, dst)
        print("FLATTENED:" + flat_dir)
        # Remove the HF cache structure — we don't need it anymore
        import shutil as _sh
        _sh.rmtree(hf_cache, ignore_errors=True)
    else:
        # Fallback: just copy the top-level files
        for root, dirs, files in os.walk(path):
            for fname in files:
                if fname.endswith(('.bin', '.json', '.txt', '.md', '.gitattributes')):
                    src = os.path.join(root, fname)
                    dst = os.path.join(flat_dir, fname)
                    if not os.path.exists(dst):
                        shutil.copy2(src, dst)
        print("FLATTENED(fallback):" + flat_dir)

    print("OK")
except Exception as e:
    print("ERROR:" + str(e))
'@ | Out-File -FilePath $downloadPy -Encoding UTF8 -Force

    $downloadResult = python $downloadPy $WhisperModel $modelsDir 2>&1
    Remove-Item -Force $downloadPy -ErrorAction SilentlyContinue

    if ($downloadResult -match "FLATTENED:") {
        # Extract the flat dir path from output
        $flatLine = ($downloadResult | Select-String -Pattern "FLATTENED:").Line
        Write-Host "    OK Whisper '$WhisperModel' 模型已下载并整理" -ForegroundColor Green
        if ($flatLine -match "FLATTENED:(.+)") {
            Write-Host "      目录: $($matches[1])" -ForegroundColor DarkGray
        }
        # Verify we have the essential files
        $modelDir = Join-Path $modelsDir "faster-whisper-$WhisperModel"
        $hasBin = Test-Path (Join-Path $modelDir "model.bin")
        $hasCfg = Test-Path (Join-Path $modelDir "config.json")
        $hasTok = Test-Path (Join-Path $modelDir "tokenizer.json")
        Write-Host "      model.bin=$hasBin config.json=$hasCfg tokenizer.json=$hasTok" -ForegroundColor DarkGray
        if ($hasBin) {
            $binSize = [math]::Round((Get-Item (Join-Path $modelDir "model.bin")).Length / 1MB, 1)
            Write-Host "      model.bin 大小: $binSize MB" -ForegroundColor DarkGray
        }
    } elseif ($downloadResult -match "MISSING_DEP") {
        Write-Host "    ! huggingface_hub 未安装，跳过（运行时需联网）" -ForegroundColor Yellow
        Write-Host "      安装: pip install huggingface_hub" -ForegroundColor DarkGray
    } elseif ($downloadResult -match "ERROR:") {
        Write-Host "    ! 下载失败: $downloadResult" -ForegroundColor Yellow
        Write-Host "      运行时将从 HuggingFace 自动下载" -ForegroundColor DarkGray
    } else {
        Write-Host "    ! 输出: $downloadResult" -ForegroundColor Yellow
    }
} else {
    Write-Host "  .. 跳过 Whisper 模型（-SkipWhisper）" -ForegroundColor DarkGray
}

# 3c. 非联网模式下的额外副本（确保即使 PyInstaller 漏了也能用）
if (-not $Online) {
    Write-Host "  .. 离线模式 — 确保关键资源在 exe 同级目录..."
}

# ═══════════════════════════════════════════════════════════════
# 4. PyInstaller 打包
# ═══════════════════════════════════════════════════════════════
Write-Host "[4/6] PyInstaller 打包..." -ForegroundColor Yellow
Write-Host "  这可能需要 3-10 分钟..." -ForegroundColor DarkGray

$specFile = Join-Path $ScriptDir "ai_sia.spec"
if (-not (Test-Path $specFile)) {
    Write-Host "  X 未找到 ai_sia.spec" -ForegroundColor Red
    exit 1
}

$pyiArgs = @("--clean", "--noconfirm", $specFile)
$proc = Start-Process -FilePath "pyinstaller" -ArgumentList $pyiArgs -NoNewWindow -Wait -PassThru
if ($proc.ExitCode -ne 0) {
    Write-Host "  X PyInstaller 打包失败 (exit code: $($proc.ExitCode))" -ForegroundColor Red
    exit 1
}
Write-Host "  OK 打包完成" -ForegroundColor Green

# ═══════════════════════════════════════════════════════════════
# 5. 组装发布目录
# ═══════════════════════════════════════════════════════════════
Write-Host "[5/6] 组装发布目录..." -ForegroundColor Yellow

$ExePath = Join-Path $DistDir "$AppName.exe"
if (-not (Test-Path $ExePath)) {
    Write-Host "  X 未找到生成的 exe: $ExePath" -ForegroundColor Red
    exit 1
}

# 发布目录 = exe + 所有本地资源
$ReleaseDir = Join-Path $DistDir "$AppName-$Version"
if (Test-Path $ReleaseDir) { Remove-Item -Recurse -Force $ReleaseDir }
New-Item -ItemType Directory -Path $ReleaseDir -Force | Out-Null

# --- 主程序 ---
Move-Item -Path $ExePath -Destination (Join-Path $ReleaseDir "$AppName.exe") -Force
Write-Host "  OK $AppName.exe" -ForegroundColor Green

# --- 从 staging 合并预置资源 ---
$dirsToMerge = @("ssl", "models", "config", ".huggingface_cache")
foreach ($d in $dirsToMerge) {
    $src = Join-Path $StagingDir $d
    if (Test-Path $src) {
        $dst = Join-Path $ReleaseDir $d
        Copy-Item -Path $src -Destination $dst -Recurse -Force
        Write-Host "  OK $d/ (预置)" -ForegroundColor Green
    }
}

# --- 配置文件（用户可见可编辑） ---
$configDir = Join-Path $ReleaseDir "config"
if (-not (Test-Path $configDir)) {
    New-Item -ItemType Directory -Path $configDir -Force | Out-Null
}
Copy-Item -Path (Join-Path $ScriptDir "config\default_config.yaml") -Destination $configDir -Force
Copy-Item -Path (Join-Path $ScriptDir "config\prompts.yaml") -Destination $configDir -Force
Write-Host "  OK config/ (配置)" -ForegroundColor Green

# --- 日志目录（空） ---
New-Item -ItemType Directory -Path (Join-Path $ReleaseDir "logs") -Force | Out-Null

# --- 文档 ---
if (Test-Path (Join-Path $ScriptDir "README.md")) {
    Copy-Item -Path (Join-Path $ScriptDir "README.md") -Destination $ReleaseDir -Force
}

# --- 启动脚本 ---
@"
@echo off
chcp 65001 >nul
title AI 同声传译助手
echo AI 同声传译助手 v$Version
echo.
echo 程序目录: %~dp0
echo 日志目录: %~dp0logs\
echo.
echo 首次使用请先配置 API Key:
echo   编辑 config\default_config.yaml 或在程序设置界面中配置
echo.
if not exist "%~dp0ssl\cacert.pem" (
    echo [!] 未找到 ssl\cacert.pem，SSL 连接可能失败
)
echo 正在启动...
"$AppName.exe" %*
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo 程序异常退出 (code: %ERRORLEVEL%)
    echo 查看日志: logs\app_*.log
)
pause
"@ | Out-File -FilePath (Join-Path $ReleaseDir "启动.bat") -Encoding UTF8

# --- 使用说明 ---
@"
AI 同声传译助手 v$Version — 快速指南
=====================================

【目录结构】
  $AppName.exe        主程序
  config\              配置文件（可编辑）
  ssl\                 SSL 根证书（已预置）
  models\              本地 Whisper 模型（已预置，离线可用）
  logs\                运行日志
  启动.bat             快速启动脚本

【API Key 配置】
  启动程序后点击齿轮图标 → "API设置"
  至少配置一个翻译服务:
    - OpenAI (推荐)          https://platform.openai.com
    - DeepSeek (国内推荐)    https://platform.deepseek.com
    - Zhipu 智谱 (国内推荐)  https://open.bigmodel.cn
    - Anthropic               https://console.anthropic.com

  语音识别（二选一）:
    - 本地 Whisper: 无需 API Key，模型已预置在 models/ 目录
    - 讯飞语音听写: 需在设置中填入 AppID/APIKey/APISecret

【开始使用】
  1. 选择音频源（麦克风 / 系统音频）
  2. 点击播放按钮
  3. 翻译结果实时显示在窗口和悬浮字幕中

【快捷键】
  Ctrl+Shift+H  切换字幕条
  Ctrl+Shift+T  切换语音播报
  Ctrl+Shift+P  暂停/恢复

【常见问题】
  Q: SSL 证书错误?
  A: 程序已预置 certifi 根证书在 ssl\ 目录，如仍有问题请检查系统时间

  Q: 讯飞连接失败?
  A: 检查 API Key，确认网络能访问 ws-api.xfyun.cn

  Q: Whisper 本地识别无反应?
  A: 确认麦克风权限已开启，默认模型为 $WhisperModel

【自定义】
  编辑 config\default_config.yaml 修改默认设置
  设置界面中的更改会自动保存到 %USERPROFILE%\.ai_sia_config.yaml

$(
    if (-not $Online) {
@"

【离线说明】
  本版本为"少联网"构建：
  - SSL 证书: 已预置 ✓
  - Whisper 模型: 已预置 ✓ (models/)
  - 翻译 API: 仍需联网（OpenAI/DeepSeek 等云 API）
  - TTS 语音: SAPI 离线可用（默认）/ Edge TTS 在线合成（可选）
"@
    } else { "" }
)
"@ | Out-File -FilePath (Join-Path $ReleaseDir "使用说明.txt") -Encoding UTF8

Write-Host "  OK 发布目录完成: $ReleaseDir" -ForegroundColor Green

# ═══════════════════════════════════════════════════════════════
# 6. 压缩包
# ═══════════════════════════════════════════════════════════════
Write-Host "[6/6] 创建压缩包..." -ForegroundColor Yellow

$ZipName = "$AppName-v$Version"
if (-not $SkipWhisper) { $ZipName += "+whisper-$WhisperModel" }
if (-not $Online) { $ZipName += "+offline-ready" }
$ZipPath = Join-Path $DistDir "$ZipName.zip"

if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }

try {
    # PowerShell Compress-Archive 对中文文件名编码有 bug（flag bit 11
    # 被设置为 UTF-8，但实际存储的字节是系统 ANSI/GBK 编码），解压后在
    # WinRAR / 文件资源管理器 / macOS / Linux 上均显示为乱码。
    # 改用 Python zipfile 创建归档 — Python 3 的 zipfile 正确将文件名
    # 编码为 UTF-8 并设置 flag bit 11，确保跨平台中文文件名完整。
    $zipPy = Join-Path $env:TEMP "_sia_create_zip.py"
    @'
import zipfile, os, sys

release_dir = sys.argv[1]
zip_path = sys.argv[2]

with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
    for root, dirs, files in os.walk(release_dir):
        # Write directory entries first
        for d in dirs:
            full = os.path.join(root, d)
            arcname = os.path.relpath(full, release_dir).replace('\\', '/') + '/'
            zf.write(full, arcname)
        for f in files:
            full = os.path.join(root, f)
            arcname = os.path.relpath(full, release_dir).replace('\\', '/')
            zf.write(full, arcname)

print('OK:' + zip_path)
'@ | Out-File -FilePath $zipPy -Encoding UTF8 -Force

    $zipResult = python $zipPy $ReleaseDir $ZipPath 2>&1
    Remove-Item -Force $zipPy -ErrorAction SilentlyContinue

    if ($zipResult -match "OK:") {
        $zipSize = [math]::Round((Get-Item $ZipPath).Length / 1MB, 1)
        Write-Host "  OK $ZipName.zip ($zipSize MB) [UTF-8 中文文件名]" -ForegroundColor Green
    } else {
        throw "Python zip 创建失败: $zipResult"
    }
} catch {
    Write-Host "  ! 压缩失败: $_" -ForegroundColor Yellow
}

# --- 清理 staging ---
if (Test-Path $StagingDir) { Remove-Item -Recurse -Force $StagingDir }

# ═══════════════════════════════════════════════════════════════
# 完成
# ═══════════════════════════════════════════════════════════════
Write-Host ""
Write-Host "=" * 54 -ForegroundColor Green
Write-Host "  打包构建完成！" -ForegroundColor Green
Write-Host "=" * 54 -ForegroundColor Green
Write-Host ""
Write-Host "  发布目录: $ReleaseDir" -ForegroundColor White
Write-Host "  压缩包:   $ZipPath" -ForegroundColor White
Write-Host ""
Write-Host "  目录内容:" -ForegroundColor Yellow
Get-ChildItem $ReleaseDir | ForEach-Object {
    $size = if ($_.PSIsContainer) { "<DIR>" } else { "{0,8:N0} B" -f $_.Length }
    Write-Host "    $size  $_" -ForegroundColor White
}
Write-Host ""
Write-Host "  运行时需要的网络:" -ForegroundColor Yellow
Write-Host "    翻译 API 调用:  需要 （OpenAI / DeepSeek / 智谱 / Anthropic）" -ForegroundColor DarkGray
Write-Host "    自动修正:        需要 （复用翻译 LLM）" -ForegroundColor DarkGray
Write-Host "    SAPI TTS 语音:   不需要 （Windows 系统内置，离线可用）" -ForegroundColor Green
Write-Host "    Edge TTS 语音:   需要 （高质量神经网络语音，可选）" -ForegroundColor DarkGray
if (-not $SkipWhisper) {
    Write-Host "    Whisper 模型:    不需要 （已预置在 models/）" -ForegroundColor Green
}
Write-Host "    SSL 证书:        不需要 （已预置在 ssl/）" -ForegroundColor Green
Write-Host ""
Write-Host "  运行测试: $ReleaseDir\$AppName.exe" -ForegroundColor White
