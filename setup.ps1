# Dictation 安裝：建立 .venv、安裝套件、下載 whisper.cpp 引擎與模型。已存在的部分會略過。
#   -Engine  gfx120X（RX 9000，預設）／gfx110X（RX 7000）／gfx1150／gfx1151／vulkan-x64／cpu-x64
#   -Model   ggml-large-v3-turbo（預設）／ggml-medium／ggml-small …（https://huggingface.co/ggerganov/whisper.cpp）
#   -R2T2    另外安裝 Confucius4-R2T2 Q8 模型與 llama.cpp ROCm 引擎（約 3.5 GB，需要 ROCm 版 -Engine）
param(
    [string]$Engine = 'gfx120X',
    [string]$Model = 'ggml-large-v3-turbo',
    [switch]$R2T2
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Root = $PSScriptRoot
$WhisperVer = 'v1.8.4'

function Step([string]$m) { Write-Host "`n== $m" -ForegroundColor Cyan }

# 下載到 .part，核對 SHA-256 後才改名；已存在就略過
function Get-Verified([string]$url, [string]$dest, [string]$sha256) {
    if (Test-Path $dest) { Write-Host "已存在，略過：$(Split-Path $dest -Leaf)"; return }
    Write-Host "下載 $url"
    curl.exe -L --fail -C - -o "$dest.part" $url
    if ($LASTEXITCODE) { throw "下載失敗：$url" }
    $got = (Get-FileHash "$dest.part" -Algorithm SHA256).Hash.ToLower()
    if ($got -ne $sha256) { Remove-Item "$dest.part"; throw "SHA-256 不符：$(Split-Path $dest -Leaf)（$got）" }
    Move-Item "$dest.part" $dest
}

# 1. Python 虛擬環境
Step 'Python 環境（.venv）'
$venvPy = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path $venvPy)) {
    if (Get-Command py -ErrorAction SilentlyContinue) { $pyExe = 'py'; $pyArgs = @('-3') }
    elseif (Get-Command python -ErrorAction SilentlyContinue) { $pyExe = 'python'; $pyArgs = @() }
    else { throw '找不到 Python 3.10 以上，請先到 https://www.python.org/downloads/ 安裝（勾選 Add to PATH）。' }
    & $pyExe @pyArgs -m venv (Join-Path $Root '.venv')
    if ($LASTEXITCODE) { throw '建立 .venv 失敗' }
}
& $venvPy -m pip install --disable-pip-version-check -q -r (Join-Path $Root 'requirements.txt')
& $venvPy -c "import sys, numpy, sounddevice, opencc; print('Python', sys.version.split()[0], '/ numpy', numpy.__version__, '/ sounddevice', sounddevice.__version__)"

# 2. whisper.cpp 引擎（lemonade-sdk/whisper.cpp-rocm）
Step "whisper.cpp 引擎（$Engine）"
$binDir = Join-Path $Root 'bin\whisper'
if (Test-Path (Join-Path $binDir 'whisper-server.exe')) {
    Write-Host '已存在，略過'
} else {
    $name = if ($Engine -like 'gfx*') { "whisper-$WhisperVer-windows-rocm-$Engine.zip" } else { "whisper-$WhisperVer-windows-$Engine.zip" }
    $url = "https://github.com/lemonade-sdk/whisper.cpp-rocm/releases/download/$WhisperVer/$name"
    $zip = Join-Path $env:TEMP $name
    Write-Host "下載 $url"
    curl.exe -L --fail -o $zip $url
    if ($LASTEXITCODE) { throw "下載失敗：$url" }
    New-Item -ItemType Directory -Force -Path $binDir | Out-Null
    Expand-Archive -Path $zip -DestinationPath $binDir -Force
    Remove-Item $zip
    if (-not (Test-Path (Join-Path $binDir 'whisper-server.exe'))) { throw "解壓後找不到 bin\whisper\whisper-server.exe" }
}

# 3. 模型
Step "模型（$Model）"
$modelDir = Join-Path $Root 'models'
$modelFile = Join-Path $modelDir "$Model.bin"
if (Test-Path $modelFile) {
    Write-Host '已存在，略過'
} else {
    New-Item -ItemType Directory -Force -Path $modelDir | Out-Null
    $url = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/$Model.bin"
    Write-Host "下載 $url"
    curl.exe -L --fail -o "$modelFile.part" $url
    if ($LASTEXITCODE) { throw "下載失敗：$url" }
    Move-Item "$modelFile.part" $modelFile
}
if ($Model -ne 'ggml-large-v3-turbo') {
    Write-Host "注意：程式預設讀 models\ggml-large-v3-turbo.bin，換模型要改 whisper_srv.py 與 record.py 的 DEFAULT_MODEL。" -ForegroundColor Yellow
}

# 4. R2T2（選用）
if ($R2T2) {
    if ($Engine -notlike 'gfx*') { throw 'R2T2 用的是 ROCm 版 llama.cpp，需要 ROCm 版 whisper 引擎（-Engine gfx120X／gfx110X／gfx1150／gfx1151）提供的 rocBLAS。' }
    Step 'R2T2 引擎（llama.cpp b12224 ROCm）'
    $llamaDir = Join-Path $Root 'bin\llama'
    if (Test-Path (Join-Path $llamaDir 'llama-server.exe')) {
        Write-Host '已存在，略過'
    } else {
        $name = 'llama-b12224-bin-win-rocm-10.0-x64.zip'
        $zip = Join-Path $env:TEMP $name
        Get-Verified "https://github.com/ggml-org/llama.cpp/releases/download/b12224/$name" $zip 'e125a67347d83b49975591a6e9d87b75fa84ad809ea7ae842072b113c6d6bfae'
        $tmp = Join-Path $env:TEMP 'dictation-llama'
        if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
        Expand-Archive -Path $zip -DestinationPath $tmp -Force
        $src = (Get-ChildItem $tmp -Recurse -Filter 'llama-server.exe' | Select-Object -First 1).DirectoryName
        if (-not $src) { throw '壓縮檔裡找不到 llama-server.exe' }
        New-Item -ItemType Directory -Force -Path $llamaDir | Out-Null
        Copy-Item (Join-Path $src 'llama-server.exe'), (Join-Path $src '*.dll') $llamaDir
        Get-ChildItem $src -Filter 'LICENSE*' | Copy-Item -Destination $llamaDir
        Remove-Item $tmp -Recurse -Force
        Remove-Item $zip
    }

    Step 'R2T2 模型（Confucius4-R2T2 Q8_0）'
    $r2Dir = Join-Path $Root 'models\r2t2'
    New-Item -ItemType Directory -Force -Path $r2Dir | Out-Null
    $hf = 'https://huggingface.co/netease-youdao/Confucius4-R2T2-GGUF/resolve/main'
    Get-Verified "$hf/Confucius4-R2T2-Q8_0.gguf" (Join-Path $r2Dir 'Confucius4-R2T2-Q8_0.gguf') '151097e43957a19984ea7de66e8144ce69b95039eb31c93da4f58db367e455c3'
    Get-Verified "$hf/mmproj-Confucius4-R2T2-Q8_0.gguf" (Join-Path $r2Dir 'mmproj-Confucius4-R2T2-Q8_0.gguf') '8dc2c67e6a0484114928142d098db7ad94ae9f34c78948ef9d37a9678418cb65'
}

Step '完成：雙擊 run.bat 啟動'
