<#
.SYNOPSIS
    声映 Sona 一键安装与环境体检脚本（Windows）
.DESCRIPTION
    1. 自动检测并在缺失时引导安装 uv 与独立虚拟环境 .venv (Python 3.12)，安装项目依赖；
    2. 从 config.example.yaml 初始化本地 config.yaml（已有配置不覆盖）；
    3. 自动检查并从上游开源官方源拉取模型权重与推理引擎（支持 Hugging Face 镜像自动回退）。
.PARAMETER CheckOnly
    仅执行环境与模型资产体检，不安装依赖、不发起网络下载。
.PARAMETER SkipDownload
    仅配置 Python 环境与 config.yaml，跳过联网下载模型与引擎。
#>
param(
    [switch]$CheckOnly,
    [switch]$SkipDownload
)

# Use Continue so native tools writing progress to stderr (e.g. uv / curl) never abort under PS 5.1;
# every native command checks $LASTEXITCODE explicitly.
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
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

# ------------------------------------------------------------------ 1. Python / uv / venv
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
        Write-Err "现有 .venv 异常或 Python 版本低于 3.10，请删除 .venv 后重新运行 install.exe 或 install.bat"
        exit 1
    }
} elseif ($CheckOnly) {
    Write-Warn "尚未创建 .venv 虚拟环境（请直接运行 install.exe 或 install.bat 创建）"
} else {
    $hasSysPy = ($PyCmd -and (Test-PythonVersion "python" @())) -or ($PyLauncher -and (Test-PythonVersion "py" @("-3")))
    if (-not $UvCmd -and -not $hasSysPy) {
        Write-Host "  未检测到 uv 或 Python 3.10+，正在自动安装 uv（官方独立包管理器）…"
        try {
            & powershell -NoProfile -ExecutionPolicy ByPass -Command "irm https://astral.sh/uv/install.ps1 | iex" 2>&1 | ForEach-Object { Write-Host "  $_" }
        } catch {
            Write-Warn "uv 自动安装脚本执行异常: $($_.Exception.Message)"
        }
        foreach ($binDir in @((Join-Path $env:USERPROFILE ".local\bin"), (Join-Path $env:USERPROFILE ".cargo\bin"))) {
            if ((Test-Path $binDir) -and -not ($env:PATH -like "*$binDir*")) {
                $env:PATH = "$binDir;$env:PATH"
            }
        }
        $UvCmd = Get-Command uv -ErrorAction SilentlyContinue
    }

    if ($UvCmd) {
        Write-Host "  检测到 uv，正在创建 Python 3.12 独立虚拟环境 (.venv)…"
        & uv venv --python 3.12 .venv 2>&1 | ForEach-Object { Write-Host "  $_" }
        if ($LASTEXITCODE -ne 0) {
            Write-Warn "uv 指定 Python 3.12 创建失败，尝试使用默认 Python 创建…"
            & uv venv .venv 2>&1 | ForEach-Object { Write-Host "  $_" }
        }
        if ($LASTEXITCODE -ne 0) { Write-Err "uv venv 创建失败"; exit 1 }
    } else {
        $sysPy = $null; $sysArgs = @()
        if ($PyCmd -and (Test-PythonVersion "python" @())) {
            $sysPy = "python"
        } elseif ($PyLauncher -and (Test-PythonVersion "py" @("-3"))) {
            $sysPy = "py"; $sysArgs = @("-3")
        }
        if (-not $sysPy) {
            Write-Err "未能检测到或自动安装 Python 3.10+ / uv。"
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
    Write-Err "缺少 config.example.yaml，请确认项目文件完整"
    exit 1
}

# ------------------------------------------------------------------ 3. Assets check & auto-fetch
Write-Step 3 "检查并自动拉取推理引擎与模型权重"

$SpeechDest = Join-Path $Root "vendor\speech.cpp\v0.15.0"
$SpeechExe  = Join-Path $SpeechDest "speech.exe"
$LlamaDest  = Join-Path $Root "vendor\llama.cpp\b13101"
$LlamaExe   = Join-Path $LlamaDest "llama-server.exe"
$VadModel   = Join-Path $Root "models\silero_vad.onnx"
$MtModel    = Join-Path $Root "models\Hy-MT3-1.8B-Q8_0.gguf"
$SpeechDir  = Join-Path $Root "models\speech.cpp"

function Try-Download($urls, $dest, $label) {
    if ($CheckOnly -or $SkipDownload) { return $false }
    $urlList = @($urls)
    $parent = Split-Path -Parent $dest
    if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
    $tmp = "$dest.part"
    $curl = Get-Command curl.exe -ErrorAction SilentlyContinue

    foreach ($u in $urlList) {
        if ([string]::IsNullOrWhiteSpace($u)) { continue }
        Write-Host "  正在下载 $label …"
        if (Test-Path $tmp) { Remove-Item -Force $tmp -ErrorAction SilentlyContinue }
        $ok = $false
        if ($curl) {
            & $curl.Source -fL --retry 3 --retry-delay 2 --connect-timeout 20 -sS -o $tmp $u 2>$null
            if ($LASTEXITCODE -eq 0 -and (Test-Path $tmp) -and ((Get-Item $tmp).Length -gt 0)) {
                $ok = $true
            }
        }
        if (-not $ok) {
            if (Test-Path $tmp) { Remove-Item -Force $tmp -ErrorAction SilentlyContinue }
            try {
                Invoke-WebRequest -Uri $u -OutFile $tmp -UseBasicParsing -TimeoutSec 600
                if ((Test-Path $tmp) -and ((Get-Item $tmp).Length -gt 0)) {
                    $ok = $true
                }
            } catch {
                $ok = $false
            }
        }
        if ($ok) {
            Move-Item -Force $tmp $dest
            Write-Ok "$label 下载完成"
            return $true
        }
        if (Test-Path $tmp) { Remove-Item -Force $tmp -ErrorAction SilentlyContinue }
    }
    Write-Warn "$label 自动下载失败（可按下方指引手动放置）"
    return $false
}

function Expand-AndFlatten($zipPath, $destDir, $expectedExe) {
    if (-not (Test-Path $destDir)) { New-Item -ItemType Directory -Force -Path $destDir | Out-Null }
    Expand-Archive -Path $zipPath -DestinationPath $destDir -Force
    if (-not (Test-Path (Join-Path $destDir $expectedExe))) {
        $found = Get-ChildItem -Path $destDir -Recurse -Filter $expectedExe -File -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($found -and ($found.Directory.FullName -ne $destDir)) {
            $nestedDir = $found.Directory.FullName
            Get-ChildItem -Path $nestedDir -Force | ForEach-Object {
                Copy-Item -Path $_.FullName -Destination $destDir -Recurse -Force
            }
            if ($nestedDir.StartsWith($destDir + "\") -or $nestedDir.StartsWith($destDir + "/")) {
                $topRel = $nestedDir.Substring($destDir.Length + 1).Split([char[]]@('\', '/'))[0]
                $topSub = Join-Path $destDir $topRel
                if (Test-Path $topSub) {
                    Remove-Item -Path $topSub -Recurse -Force -ErrorAction SilentlyContinue
                }
            }
        }
    }
}

function Invoke-SpeechPull($modelId, $pattern) {
    $prevHf = $env:HF_ENDPOINT
    try {
        $env:SPEECH_MODEL_DIR = $SpeechDir
        & $SpeechExe pull $modelId 2>&1 | ForEach-Object { Write-Host "  $_" }
        $ok = @(Get-ChildItem -Path $SpeechDir -Recurse -Filter $pattern -ErrorAction SilentlyContinue).Count -gt 0
        if (-not $ok -and [string]::IsNullOrWhiteSpace($prevHf)) {
            Write-Warn "直连 Hugging Face 拉取失败，尝试使用国内镜像 (hf-mirror.com)…"
            $env:HF_ENDPOINT = "https://hf-mirror.com"
            & $SpeechExe pull $modelId 2>&1 | ForEach-Object { Write-Host "  $_" }
            $ok = @(Get-ChildItem -Path $SpeechDir -Recurse -Filter $pattern -ErrorAction SilentlyContinue).Count -gt 0
        }
        return $ok
    } finally {
        if ($null -eq $prevHf) {
            Remove-Item Env:HF_ENDPOINT -ErrorAction SilentlyContinue
        } else {
            $env:HF_ENDPOINT = $prevHf
        }
    }
}

$Missing = @()

# 3.1 Silero VAD (~2 MB)
if (Test-Path $VadModel) {
    Write-Ok "Silero VAD 已就位: models\silero_vad.onnx"
} else {
    $vadUrls = @(
        "https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx",
        "https://hf-mirror.com/snakers4/silero-vad/resolve/main/src/silero_vad/data/silero_vad.onnx"
    )
    if (-not (Try-Download $vadUrls $VadModel "Silero VAD (~2 MB)")) {
        $Missing += [PSCustomObject]@{
            Name = "Silero VAD 语音检测模型 (~2 MB)"
            Path = "models\silero_vad.onnx"
            Url  = "https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx"
        }
    }
}

# 3.2 speech.cpp engine
if (Test-Path $SpeechExe) {
    Write-Ok "speech.cpp 引擎已就位: vendor\speech.cpp\v0.15.0\speech.exe"
} else {
    $speechZip = Join-Path $Root "vendor\speech.cpp\speech-0.15.0-windows-x64-vulkan.zip"
    $speechUrl = "https://github.com/nyosegawa/speech.cpp/releases/download/v0.15.0/speech-0.15.0-windows-x64-vulkan.zip"
    if (Try-Download $speechUrl $speechZip "speech.cpp v0.15.0 (Vulkan)") {
        try {
            Expand-AndFlatten $speechZip $SpeechDest "speech.exe"
            Remove-Item -Force $speechZip -ErrorAction SilentlyContinue
            if (Test-Path $SpeechExe) {
                Write-Ok "speech.cpp 引擎已解压就位"
            }
        } catch {
            Write-Warn "解压 speech.cpp 失败: $($_.Exception.Message)"
        }
    }
    if (-not (Test-Path $SpeechExe)) {
        $Missing += [PSCustomObject]@{
            Name = "speech.cpp 语音识别引擎 (Windows x64 Vulkan)"
            Path = "vendor\speech.cpp\v0.15.0\speech.exe"
            Url  = "https://github.com/nyosegawa/speech.cpp/releases/tag/v0.15.0"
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
    $HaasFound = Invoke-SpeechPull "haas-ja-v1.0-dialogue" "*Haas*gguf"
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
    $CohereFound = Invoke-SpeechPull "cohere-transcribe-2.0:q4_k" "*cohere*gguf"
}
if (-not $CohereFound) {
    $Missing += [PSCustomObject]@{
        Name = "英语/混说识别模型 cohere-transcribe-2.0:q4_k (~1.2 GB)"
        Path = "models\speech.cpp\（或运行 SPEECH_MODEL_DIR=models\speech.cpp speech.exe pull cohere-transcribe-2.0:q4_k）"
        Url  = "https://huggingface.co/sakasegawa/cohere-transcribe-2.0-GGUF"
    }
}

# 3.4 llama-server engine (auto-detect NVIDIA CUDA vs Vulkan fallback)
if (Test-Path $LlamaExe) {
    Write-Ok "llama.cpp 翻译引擎已就位: vendor\llama.cpp\b13101\llama-server.exe"
} else {
    $hasNvidia = $null -ne (Get-Command nvidia-smi -ErrorAction SilentlyContinue)
    if ($hasNvidia) {
        $llamaZip = Join-Path $Root "vendor\llama.cpp\llama-b13101-bin-win-cuda-12.4-x64.zip"
        $cudartZip = Join-Path $Root "vendor\llama.cpp\cudart-llama-bin-win-cuda-12.4-x64.zip"
        $llamaUrl = "https://github.com/ggml-org/llama.cpp/releases/download/b13101/llama-b13101-bin-win-cuda-12.4-x64.zip"
        $cudartUrl = "https://github.com/ggml-org/llama.cpp/releases/download/b13101/cudart-llama-bin-win-cuda-12.4-x64.zip"
        if (Try-Download $llamaUrl $llamaZip "llama.cpp b13101 (Windows CUDA 12.4)") {
            if (Try-Download $cudartUrl $cudartZip "llama.cpp CUDA 12.4 运行时 DLL") {
                try {
                    Expand-AndFlatten $llamaZip $LlamaDest "llama-server.exe"
                    Expand-AndFlatten $cudartZip $LlamaDest "cudart64_*.dll"
                    Remove-Item -Force $llamaZip -ErrorAction SilentlyContinue
                    Remove-Item -Force $cudartZip -ErrorAction SilentlyContinue
                    if (Test-Path $LlamaExe) { Write-Ok "llama.cpp CUDA 引擎已解压就位" }
                } catch {
                    Write-Warn "解压 llama.cpp 失败: $($_.Exception.Message)"
                }
            }
        }
    } else {
        $llamaZip = Join-Path $Root "vendor\llama.cpp\llama-b13101-bin-win-vulkan-x64.zip"
        $llamaUrl = "https://github.com/ggml-org/llama.cpp/releases/download/b13101/llama-b13101-bin-win-vulkan-x64.zip"
        if (Try-Download $llamaUrl $llamaZip "llama.cpp b13101 (Windows Vulkan)") {
            try {
                Expand-AndFlatten $llamaZip $LlamaDest "llama-server.exe"
                Remove-Item -Force $llamaZip -ErrorAction SilentlyContinue
                if (Test-Path $LlamaExe) { Write-Ok "llama.cpp Vulkan 引擎已解压就位" }
            } catch {
                Write-Warn "解压 llama.cpp 失败: $($_.Exception.Message)"
            }
        }
    }

    if (-not (Test-Path $LlamaExe)) {
        $Missing += [PSCustomObject]@{
            Name = "llama.cpp 翻译推理引擎 (b13101, Windows x64 CUDA / Vulkan)"
            Path = "vendor\llama.cpp\b13101\llama-server.exe"
            Url  = "https://github.com/ggml-org/llama.cpp/releases/tag/b13101"
        }
    }
}

# 3.5 Hy-MT3 translation GGUF (~1.9 GB)
if (Test-Path $MtModel) {
    Write-Ok "翻译模型已就位: models\Hy-MT3-1.8B-Q8_0.gguf"
} else {
    $mtUrls = @(
        "https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF/resolve/main/Hy-MT3-1.8B-Q8_0.gguf",
        "https://hf-mirror.com/tencent/Hy-MT3-1.8B-GGUF/resolve/main/Hy-MT3-1.8B-Q8_0.gguf"
    )
    if (-not (Try-Download $mtUrls $MtModel "Hy-MT3-1.8B-Q8_0.gguf (~1.9 GB)")) {
        $Missing += [PSCustomObject]@{
            Name = "Hy-MT3-1.8B 翻译权重 (Q8_0 GGUF, ~1.9 GB)"
            Path = "models\Hy-MT3-1.8B-Q8_0.gguf"
            Url  = "https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF"
        }
    }
}

# ------------------------------------------------------------------ 4. Summary
Write-Step 4 "安装检查结果"

if ($Missing.Count -eq 0) {
    Write-Ok "全部运行环境、引擎与模型权重均已就位！"
    Write-Host ""
    Write-Host "  下一步：" -ForegroundColor Green
    Write-Host "    - 双击桌面「声映 Sona」快捷方式或 sona.exe 启动"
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
    Write-Host "  放置完成后，可再次运行 install.exe 或 install.bat -CheckOnly 验证状态。" -ForegroundColor Cyan
    exit 2
}
