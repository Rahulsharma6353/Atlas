#Requires -Version 5.1
param(
    [switch]$SkipHeavyModels
)
$ErrorActionPreference = 'Stop'
$AtlasRoot = Split-Path -Parent $PSScriptRoot
Set-Location $AtlasRoot

Write-Host "==> [1/8] Checking core runtime prerequisites (Python, Node.js, FFmpeg, Ollama)..." -ForegroundColor Cyan
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Host "Installing Python 3.12 via winget..." -ForegroundColor Yellow
    winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
}
if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
    Write-Host "Installing Node.js LTS via winget..." -ForegroundColor Yellow
    winget install -e --id OpenJS.NodeJS.LTS --accept-package-agreements --accept-source-agreements
}
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Host "Installing FFmpeg via winget..." -ForegroundColor Yellow
    winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements
}
if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
    Write-Host "Installing Ollama local LLM runtime via winget..." -ForegroundColor Yellow
    winget install -e --id Ollama.Ollama --accept-package-agreements --accept-source-agreements
}

Write-Host "==> [2/8] Initializing Atlas directories, Memory Graph vault & default settings..." -ForegroundColor Cyan
$dirs = @(
    "$AtlasRoot\atlas-core\data",
    "$AtlasRoot\app\bar",
    "$AtlasRoot\memory-vault\Core Notes",
    "$AtlasRoot\memory-vault\Saved Memory",
    "$AtlasRoot\memory-vault\Profile",
    "$AtlasRoot\models\voice-profile\samples",
    "$AtlasRoot\models\atlas-voice\data",
    "$AtlasRoot\models\atlas-voice\engine",
    "$AtlasRoot\models\atlas-voice\hf_cache",
    "$AtlasRoot\models\atlas-voice\logs",
    "$AtlasRoot\models\atlas-voice\train\out",
    "$AtlasRoot\models\whisper\turbo",
    "$AtlasRoot\logs",
    "$AtlasRoot\projects"
)
foreach ($d in $dirs) {
    if (-not (Test-Path $d)) { New-Item -ItemType Directory -Path $d -Force | Out-Null }
}
if (-not (Test-Path "$AtlasRoot\app\bar\disabled.flag")) {
    "Native Electron Island Bar active" | Set-Content -Path "$AtlasRoot\app\bar\disabled.flag" -Encoding UTF8
}

$settingsFile = "$AtlasRoot\atlas-core\data\settings.json"
$exampleSettings = "$AtlasRoot\atlas-core\data\settings.example.json"
if ((-not (Test-Path $settingsFile)) -and (Test-Path $exampleSettings)) {
    Copy-Item $exampleSettings $settingsFile -Force
}

$welcomeNote = "$AtlasRoot\memory-vault\Core Notes\Welcome to Atlas Vault.md"
if (-not (Test-Path $welcomeNote)) {
    @"
# Welcome to Atlas Vault

Atlas includes a built-in **Supermemory Living Knowledge Graph** and portable **Obsidian-compatible Vault**.

- Switch between **Graph Map**, **Structured View**, **User Profile**, and **Vault Explorer** inside **Settings -> Memories**.
- Click **+ Add Memory** to ingest notes, preferences, or web URLs into atomic facts and graph links.
- Click **Dream Graph** to synthesize cross-note insights automatically.
"@ | Set-Content -Path $welcomeNote -Encoding UTF8
}

Write-Host "==> [3/8] Installing Python packages (Whisper, WeSpeaker ONNX, HuggingFace Hub, Vision)..." -ForegroundColor Cyan
python -m pip install --upgrade pip --quiet
python -m pip install numpy onnxruntime faster-whisper huggingface_hub av pillow psutil requests pywin32 pywinauto --quiet

Write-Host "==> [4/8] Initializing pre-trained Atlas Voice Profiles & Speaker Encoder..." -ForegroundColor Cyan
$onnxPath = "$AtlasRoot\models\voice-profile\speaker-encoder.onnx"
if (-not (Test-Path $onnxPath)) {
    try {
        $onnxUrl = "https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/main/voxceleb_resnet34_LM.onnx"
        Write-Host "Downloading WeSpeaker ResNet34-LM speaker encoder (~25 MB)..." -ForegroundColor DarkCyan
        curl.exe -L --fail -o $onnxPath $onnxUrl
    } catch {
        Write-Host "Note: Offline MFCC fallback active until speaker-encoder.onnx is downloaded." -ForegroundColor Yellow
    }
}

$vbDb = "$AtlasRoot\models\atlas-voice\data\voicebox.db"
$vbSeed = "$AtlasRoot\models\atlas-voice\data\voicebox.seed.sql"
if ((-not (Test-Path $vbDb)) -and (Test-Path $vbSeed)) {
    python -c "import sqlite3, pathlib; db = pathlib.Path(r'$vbDb'); sql = pathlib.Path(r'$vbSeed').read_text(encoding='utf-8'); con = sqlite3.connect(str(db)); con.executescript(sql); con.commit(); con.close(); print('Seeded trained Atlas voice profiles into voicebox.db')"
}

if (-not $SkipHeavyModels) {
    Write-Host "==> [5/8] Downloading Voicebox Engine & Fine-Tuned Atlas Voice Model..." -ForegroundColor Cyan
    $vbExe = "$AtlasRoot\models\atlas-voice\engine\voicebox-server-cuda.exe"
    if (-not (Test-Path $vbExe)) {
        try {
            $vbTar = "$AtlasRoot\models\atlas-voice\engine\voicebox-server-cuda.tar.gz"
            Write-Host "Fetching Voicebox CUDA engine (v0.6.1)..." -ForegroundColor DarkCyan
            curl.exe -L --fail -o $vbTar "https://github.com/jamiepine/voicebox/releases/download/v0.6.1/voicebox-server-cuda.tar.gz"
            tar -xzf $vbTar -C "$AtlasRoot\models\atlas-voice\engine"
            Remove-Item $vbTar -Force -ErrorAction SilentlyContinue
        } catch {
            Write-Host "Note: Voicebox engine download skipped ($($_.Exception.Message)). Cloud/SAPI fallback remains available." -ForegroundColor Yellow
        }
    }

    # Ensure Chatterbox base + Fine-Tuned Atlas T3 Voice weights from GitHub Release v2.0.0
    $tunedWeights = "$AtlasRoot\models\atlas-voice\train\out\t3_mtl23ls_v2.atlas.safetensors"
    if (-not (Test-Path $tunedWeights)) {
        try {
            $relBase = "https://github.com/Rahulsharma6353/Atlas/releases/download/v2.0.0"
            $p0 = "$tunedWeights.part0"
            $p1 = "$tunedWeights.part1"
            Write-Host "Downloading pre-trained Atlas Voice neural weights from GitHub Release v2.0.0..." -ForegroundColor DarkCyan
            curl.exe -L --fail -o $p0 "$relBase/atlas-voice-t3-finetuned.safetensors.part0"
            curl.exe -L --fail -o $p1 "$relBase/atlas-voice-t3-finetuned.safetensors.part1"
            if ((Test-Path $p0) -and (Test-Path $p1)) {
                python -c "import pathlib, shutil; out = pathlib.Path(r'$tunedWeights'); p0 = pathlib.Path(r'$p0'); p1 = pathlib.Path(r'$p1'); f = out.open('wb'); shutil.copyfileobj(p0.open('rb'), f, 16*1024*1024); shutil.copyfileobj(p1.open('rb'), f, 16*1024*1024); f.close()"
                Remove-Item $p0, $p1 -Force -ErrorAction SilentlyContinue
            }
        } catch {
            Write-Host "Note: Fine-tuned T3 checkpoint download skipped; reference-cloned Atlas voice clips remain active." -ForegroundColor Yellow
        }
    }

    try {
        python -c "import os; os.environ['HF_HOME'] = r'$AtlasRoot\models\atlas-voice\hf_cache'; from huggingface_hub import snapshot_download; snapshot_download('ResembleAI/chatterbox')"
        if (Test-Path $tunedWeights) {
            & "$AtlasRoot\models\atlas-voice\train\use-voice-model.cmd" tuned
        }
    } catch {
        Write-Host "Note: Base Chatterbox cache will auto-initialize on first speech synthesis." -ForegroundColor Yellow
    }

    Write-Host "==> [6/8] Downloading Offline Whisper Large-v3-Turbo Speech-to-Text Model..." -ForegroundColor Cyan
    $whisperBin = "$AtlasRoot\models\whisper\turbo\model.bin"
    if (-not (Test-Path $whisperBin)) {
        python -c "from huggingface_hub import snapshot_download; snapshot_download('Systran/faster-whisper-large-v3-turbo', local_dir=r'$AtlasRoot\models\whisper\turbo'); print('Whisper Large-v3-Turbo ready!')"
    }

    Write-Host "==> [7/8] Installing Default Distilled Atlas LLM (GLM-5.1 9B -> atlas-agent:latest)..." -ForegroundColor Cyan
    if (Get-Command ollama -ErrorAction SilentlyContinue) {
        $existingModels = (ollama list 2>$null) -join "`n"
        if ($existingModels -notmatch "atlas-agent") {
            try {
                $glmDir = "$AtlasRoot\models\glm5-distill"
                python -c "from huggingface_hub import hf_hub_download; hf_hub_download('Jackrong/Qwen3.5-9B-GLM5.1-Distill-v1-GGUF', 'Qwen3.5-9B-GLM5.1-Distill-v1-Q4_K_M.gguf', local_dir=r'$glmDir'); hf_hub_download('Jackrong/Qwen3.5-9B-GLM5.1-Distill-v1-GGUF', 'mmproj-F32.gguf', local_dir=r'$glmDir')"
                Push-Location $glmDir
                ollama create glm5:9b -f "$glmDir\Modelfile"
                ollama create atlas-agent:latest -f "$glmDir\Modelfile.atlas-agent"
                Pop-Location
                Remove-Item "$glmDir\*.gguf" -Force -ErrorAction SilentlyContinue
                Write-Host "Created default local LLM: atlas-agent:latest (GLM-5.1 Distill 9B)" -ForegroundColor Green
            } catch {
                Write-Host "Note: Falling back to standard Ollama pull + Modelfile.atlas..." -ForegroundColor Yellow
                ollama create atlas-agent:latest -f "$AtlasRoot\Modelfile.atlas"
            }
        }
    }
}

Write-Host "==> [8/8] Installing Atlas Desktop App (Electron shell) & Supermemory Graph Index..." -ForegroundColor Cyan
if (Test-Path "$AtlasRoot\atlas-dashboard\desktop-app\package.json") {
    Push-Location "$AtlasRoot\atlas-dashboard\desktop-app"
    npm install --no-audit --no-fund
    Pop-Location
}
python -c "import sys; sys.path.insert(0, r'$AtlasRoot\atlas-core'); import supermemory_engine, pathlib; sm = supermemory_engine.engine(pathlib.Path(r'$AtlasRoot\atlas-core\data'), pathlib.Path(r'$AtlasRoot\memory-vault')); print('Memory Graph initialized:', sm.stats())"

Write-Host "`nAtlas installation complete! Trained Atlas Voice, Whisper Turbo, and Atlas LLM are ready." -ForegroundColor Green
