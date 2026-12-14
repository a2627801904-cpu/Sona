<#
.SYNOPSIS
    声映 Sona 一键安装与环境体检脚本（Windows）
.DESCRIPTION
    1. 检测 Python (>=3.10) / uv 并创建独立虚拟环境 .venv，安装项目依赖；
    2. 从 config.example.yaml 初始化本地 config.yaml（已有配置不覆盖）；
    3. 检查 models/ 与 vendor/ 下的模型权重和推理引擎，支持自动拉取或输出精确手动下载指引。
.PARAMETER CheckOnly
    仅执行环境与模型资产体检，不安装依赖、不发起网络下载。
.PARAMETER SkipDownload
    仅配置 Python 环境与 config.yaml，跳过联网下载模型与引擎。
#>
param(
    [switch]$CheckOnly,
    [switch]$SkipDownload
)

# Use Continue so native tools writing progress to stderr (e.g. uv) never abort under PS 5.1;
# every native command checks $LASTEXITCODE explicitly.
$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

function Write-Step($num, $title) {
    Write-Host ""
    Write-Host "[$num/4] $title" -ForegroundColor Cyan
}
function Write-Ok($msg)   { Write-Host "  [OK]   $msg" -ForegroundColor Green }
function Write-Warn($msg) { Write-Host "  [提示] $msg" -ForegroundColor Yellow }
function Write-Err($msg)  { Write-Host "  [失败] $msg" -ForegroundColor Red }

Write-Host "==================================================" -ForegroundColor Cyan
Write-Host "  声映 Sona · 本地实时双语字幕一键安装向导" -ForegroundColor Cyan
Write-Host "==================================================" -ForegroundColor Cyan

# ------------------------------------------------------------------ 1. Python / venv
Write-Step 1 "检查 Python 环境与虚拟环境 (.venv)"

$VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
$UvCmd = Get-Command uv -ErrorAction SilentlyContinue
$PyCmd = Get-Command python -ErrorAction SilentlyContinue
$PyLauncher = Get-Command py -ErrorAction SilentlyContinue

function Test-PythonVersion($exe, $extraArgs) {
    try {
        $ver = & $exe @extraArgs -c "import sys; print(str(sys.version_info[0]) + chr(46) + str(sys.version_info[1])); sys.exit(0 if sys.version_info >= (3,10) else 1)" 2>$null
        if ($LASTEXITCODE -eq 0) { return $ver.Trim() }
    } catch {}
    return $null
}

if (Test-Path $VenvPy) {
    $ver = Test-PythonVersion $VenvPy @()
    if ($ver) {
        Write-Ok "已检测到虚拟环境 .venv (Python $ver)"
    } else {
        Write-Err "现有 .venv 异常或 Python 版本低于 3.10，请删除 .venv 后重新运行 install.bat"
        exit 1
    }
} elseif ($CheckOnly) {
    Write-Warn "尚未创建 .venv 虚拟环境（请直接运行 install.bat 创建）"
} else {
    if ($UvCmd) {
        Write-Host "  检测到 uv，正在创建 .venv 虚拟环境…"
        & uv venv .venv 2>&1 | ForEach-Object { Write-Host "  $_" }
        if ($LASTEXITCODE -ne 0) { Write-Err "uv venv 创建失败"; exit 1 }
    } else {
        $sysPy = $null; $sysArgs = @()
        if ($PyCmd -and (Test-PythonVersion "python" @())) {
            $sysPy = "python"
        } elseif ($PyLauncher -and (Test-PythonVersion "py" @("-3"))) {
            $sysPy = "py"; $sysArgs = @("-3")
        }
        if (-not $sysPy) {
            Write-Err "未检测到 Python 3.10+ 或 uv。"
            Write-Host "  请任选其一安装后重试："
            Write-Host "    - Python 官方安装器: https://www.python.org/downloads/ （勾选 Add Python to PATH）"
            Write-Host "    - 或 uv: powershell -ExecutionPolicy ByPass -c `"irm https://astral.sh/uv/install.ps1 | iex`""
            exit 1
        }
        Write-Host "  正在使用 $sysPy 创建 .venv 虚拟环境…"
        & $sysPy @sysArgs -m venv .venv 2>&1 | ForEach-Object { Write-Host "  $_" }
        if ($LASTEXITCODE -ne 0) { Write-Err "创建虚拟环境失败"; exit 1 }
    }
    Write-Ok "虚拟环境创建完成: .venv"
}

if (-not $CheckOnly -and (Test-Path $VenvPy)) {
    Write-Host "  正在安装/校验 Python 依赖（首次约需 1-2 分钟）…"
    if ($UvCmd) {
        & uv pip install --link-mode=copy --python $VenvPy -e . 2>&1 | ForEach-Object { Write-Host "  $_" }
    } else {
        & $VenvPy -m pip install --upgrade pip 2>&1 | ForEach-Object { Write-Host "  $_" }
        & $VenvPy -m pip install -e . 2>&1 | ForEach-Object { Write-Host "  $_" }
    }
    if ($LASTEXITCODE -ne 0) {
        Write-Err "依赖安装失败。若网络访问 PyPI 较慢，可临时设置镜像后重试："
        Write-Host "    set PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple"
        exit 1
    }
    Write-Ok "Python 依赖已就绪"
}

# ------------------------------------------------------------------ 2. Config & dirs
Write-Step 2 "初始化目录结构与本地配置 (config.yaml)"

foreach ($dir in @("models", "models\speech.cpp", "vendor", "logs")) {
    $full = Join-Path $Root $dir
    if (-not (Test-Path $full)) {
        New-Item -ItemType Directory -Force -Path $full | Out-Null
    }
}
Write-Ok "本地目录已就绪: models/、vendor/、logs/"

$CfgFile = Join-Path $Root "config.yaml"
$CfgExample = Join-Path $Root "config.example.yaml"
if (Test-Path $CfgFile) {
    Write-Ok "保留已有 config.yaml（未覆盖）"
} elseif (Test-Path $CfgExample) {
    if ($CheckOnly) {
        Write-Warn "尚未生成 config.yaml（运行时将自动从 config.example.yaml 复制）"
    } else {
        Copy-Item $CfgExample $CfgFile
        Write-Ok "已从 config.example.yaml 生成 config.yaml"
    }
} else {
    Write-Err "缺少 config.example.yaml，请确认仓库文件完整"
    exit 1
}

# ------------------------------------------------------------------ 3. Assets check & optional fetch
Write-Step 3 "检查推理引擎与模型权重"

$SpeechExe = Join-Path $Root "vendor\speech.cpp\v0.15.0\speech.exe"
$LlamaExe  = Join-Path $Root "vendor\llama.cpp\b13101\llama-server.exe"
$VadModel  = Join-Path $Root "models\silero_vad.onnx"
$MtModel   = Join-Path $Root "models\Hy-MT3-1.8B-Q8_0.gguf"
$SpeechDir = Join-Path $Root "models\speech.cpp"

function Try-Download($url, $dest, $label) {
    if ($CheckOnly -or $SkipDownload) { return $false }
    Write-Host "  正在下载 $label …"
    try {
        $parent = Split-Path -Parent $dest
        if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
        $tmp = "$dest.part"
        Invoke-WebRequest -Uri $url -OutFile $tmp -UseBasicParsing -TimeoutSec 120
        Move-Item -Force $tmp $dest
        Write-Ok "$label 下载完成"
        return $true
    } catch {
        if (Test-Path "$dest.part") { Remove-Item -Force "$dest.part" -ErrorAction SilentlyContinue }
        Write-Warn "$label 自动下载失败（网络受限可按下方指引手动放置）: $($_.Exception.Message)"
        return $false
    }
}

$Missing = @()

# 3.1 Silero VAD (~2 MB)
if (Test-Path $VadModel) {
    Write-Ok "Silero VAD 已就位: models\silero_vad.onnx"
} else {
    $vadUrl = "https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx"
    if (-not (Try-Download $vadUrl $VadModel "Silero VAD (2 MB)")) {
        $Missing += [PSCustomObject]@{
            Name = "Silero VAD 语音检测模型 (~2 MB)"
            Path = "models\silero_vad.onnx"
            Url  = $vadUrl
        }
    }
}

# 3.2 speech.cpp engine
if (Test-Path $SpeechExe) {
    Write-Ok "speech.cpp 引擎已就位: vendor\speech.cpp\v0.15.0\speech.exe"
} else {
    $speechZip = Join-Path $Root "vendor\speech.cpp\speech-0.15.0-windows-x64-vulkan.zip"
    $speechUrl = "https://github.com/speech-cpp/speech.cpp/releases/download/v0.15.0/speech-0.15.0-windows-x64-vulkan.zip"
    if (Try-Download $speechUrl $speechZip "speech.cpp v0.15.0 (Vulkan)") {
        try {
            Expand-Archive -Path $speechZip -DestinationPath (Join-Path $Root "vendor\speech.cpp\v0.15.0") -Force
            Remove-Item -Force $speechZip -ErrorAction SilentlyContinue
        } catch {
            Write-Warn "解压 speech.cpp 失败: $($_.Exception.Message)"
        }
    }
    if (-not (Test-Path $SpeechExe)) {
        $Missing += [PSCustomObject]@{
            Name = "speech.cpp 语音识别引擎 (Windows x64 Vulkan)"
            Path = "vendor\speech.cpp\v0.15.0\speech.exe"
            Url  = "https://github.com/speech-cpp/speech.cpp/releases/tag/v0.15.0"
        }
    }
}

# 3.3 ASR models (Haas-ja & Cohere 2.0)
$HaasFound = @(Get-ChildItem -Path $SpeechDir -Recurse -Filter "*Haas*gguf" -ErrorAction SilentlyContinue).Count -gt 0
$CohereFound = @(Get-ChildItem -Path $SpeechDir -Recurse -Filter "*cohere*gguf" -ErrorAction SilentlyContinue).Count -gt 0

if ($HaasFound) {
    Write-Ok "日语 ASR 模型已就位 (Haas-ja-v1.0-dialogue)"
} elseif ((Test-Path $SpeechExe) -and -not $CheckOnly -and -not $SkipDownload) {
    Write-Host "  正在通过 speech.exe 拉取日语模型 haas-ja-v1.0-dialogue (~650 MB)…"
    $env:SPEECH_MODEL_DIR = $SpeechDir
    & $SpeechExe pull haas-ja-v1.0-dialogue
    $HaasFound = @(Get-ChildItem -Path $SpeechDir -Recurse -Filter "*Haas*gguf" -ErrorAction SilentlyContinue).Count -gt 0
}
if (-not $HaasFound) {
    $Missing += [PSCustomObject]@{
        Name = "日语识别模型 Haas-ja-v1.0-dialogue (~650 MB)"
        Path = "models\speech.cpp\（或运行 SPEECH_MODEL_DIR=models\speech.cpp speech.exe pull haas-ja-v1.0-dialogue）"
        Url  = "https://huggingface.co/sakasegawa/Haas-ja-v1.0-dialogue-GGUF"
    }
}

if ($CohereFound) {
    Write-Ok "英语/混说 ASR 模型已就位 (cohere-transcribe-2.0:q4_k)"
} elseif ((Test-Path $SpeechExe) -and -not $CheckOnly -and -not $SkipDownload) {
    Write-Host "  正在通过 speech.exe 拉取英语/混说模型 cohere-transcribe-2.0:q4_k (~1.2 GB)…"
    $env:SPEECH_MODEL_DIR = $SpeechDir
    & $SpeechExe pull "cohere-transcribe-2.0:q4_k"
    $CohereFound = @(Get-ChildItem -Path $SpeechDir -Recurse -Filter "*cohere*gguf" -ErrorAction SilentlyContinue).Count -gt 0
}
if (-not $CohereFound) {
    $Missing += [PSCustomObject]@{
        Name = "英语/混说识别模型 cohere-transcribe-2.0:q4_k (~1.2 GB)"
        Path = "models\speech.cpp\（或运行 SPEECH_MODEL_DIR=models\speech.cpp speech.exe pull cohere-transcribe-2.0:q4_k）"
        Url  = "https://huggingface.co/sakasegawa/cohere-transcribe-2.0-GGUF"
    }
}

# 3.4 llama-server engine
if (Test-Path $LlamaExe) {
    Write-Ok "llama.cpp 翻译引擎已就位: vendor\llama.cpp\b13101\llama-server.exe"
} else {
    $Missing += [PSCustomObject]@{
        Name = "llama.cpp 翻译推理引擎 (Windows x64 CUDA，含 cudart/cublas DLL)"
        Path = "vendor\llama.cpp\b13101\llama-server.exe"
        Url  = "https://github.com/ggml-org/llama.cpp/releases"
    }
}

# 3.5 Hy-MT3 translation GGUF (~1.9 GB)
if (Test-Path $MtModel) {
    Write-Ok "翻译模型已就位: models\Hy-MT3-1.8B-Q8_0.gguf"
} else {
    $Missing += [PSCustomObject]@{
        Name = "Hy-MT3-1.8B 翻译权重 (Q8_0 GGUF, ~1.9 GB)"
        Path = "models\Hy-MT3-1.8B-Q8_0.gguf"
        Url  = "https://huggingface.co/tencent/HY-MT1.5-1.8B-GGUF （或对应 Hy-MT3-1.8B-Q8_0.gguf 仓库）"
    }
}

# ------------------------------------------------------------------ 4. Summary
Write-Step 4 "安装检查结果"

if ($Missing.Count -eq 0) {
    Write-Ok "全部运行环境、引擎与模型权重均已就位！"
    Write-Host ""
    Write-Host "  下一步：" -ForegroundColor Green
    Write-Host "    - 双击 start.bat           启动桌面字幕浮窗（推荐）"
    Write-Host "    - 双击 start_headless.bat  仅启动后台服务与 Web 副屏"
    exit 0
} else {
    Write-Warn "还有 $($Missing.Count) 项大型模型或引擎未就位，请按以下指引下载并放到对应路径："
    foreach ($item in $Missing) {
        Write-Host ""
        Write-Host "  • $($item.Name)" -ForegroundColor Yellow
        Write-Host "    下载地址: $($item.Url)"
        Write-Host "    放置路径: $($item.Path)"
    }
    Write-Host ""
    Write-Host "  放置完成后，可再次运行 install.bat -CheckOnly 验证状态，或直接双击 start.bat 启动。" -ForegroundColor Cyan
    exit 2
}
