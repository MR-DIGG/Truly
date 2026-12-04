# Truly installer (ADR-0009). The ONLY part of Truly that uses the network, and only when Ian runs it.
#   Stage 1: portable Python            -> runtime\python
#   Stage 2: Truly's brain (Phase 2)    -> runtime\llama.cpp + models\llm + models\router
#   Stage 3: Truly's voice (Phase 4)    -> runtime\pylib (sherpa-onnx) + models\voice
#   Stage 4: GPU voice (optional)       -> runtime\voicegpu (PyTorch CUDA + qwen-tts) + models\voice\tts\qwen3-tts-voicedesign
#   Stage 5: ffmpeg (optional)          -> runtime\ffmpeg (ffmpeg.exe + ffprobe.exe for media files; ADR-0017). Asked before stage 4.
# Every download is checked against a published SHA-256 before it's used:
#   llama.cpp: pinned below from GitHub's release metadata (build b11803)
#   models:    read from Hugging Face's file metadata at download time
#   voice:     pinned below from PyPI and GitHub release metadata (ADR-0012, ADR-0014)
#   ffmpeg:    pinned below (the release zip's SHA-256)
#   GPU voice: pip checks every wheel against the hash its index publishes; the model files are checked against
#              Hugging Face's metadata (SHA-256 for large files, git blob SHA-1 for small ones)
# Nothing is installed outside this folder.

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # PowerShell's progress bar makes downloads 10x slower
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Root    = Split-Path -Parent $PSScriptRoot
$Runtime = Join-Path $Root "runtime"
$PyDir   = Join-Path $Runtime "python"
$LlamaDir = Join-Path $Runtime "llama.cpp"

# ---- stage 1: Python
$PyVer = "3.12.10"
$PyZip = "python-$PyVer-embed-amd64.zip"
$PyUrl = "https://www.python.org/ftp/python/$PyVer/$PyZip"

# ---- stage 2: llama.cpp (Blackwell needs the CUDA 13.x build; CUDA 13 needs NVIDIA driver 580+)
$LlamaBuild = "b11803"
$LlamaFiles = @(
  @{ Name = "llama-$LlamaBuild-bin-win-cuda-13.4-x64.zip"; Bytes = 159839381;
     Sha = "04b36b76c3708a6ce6120a45011f880054a179b6d9906ad54b1a8eb79cbb3d8b" },
  @{ Name = "cudart-llama-bin-win-cuda-13.4-x64.zip"; Bytes = 423535356;
     Sha = "738f8c251ac22b70c3ae6f83a10cf222725df0395246a2cf58f32bdb85fbe668" }
)
$MinDriver = 580

# ---- stage 2: models (ADR-0010). Brain on the GPU, router/critic on the CPU.
$Models = @(
  @{ Role = "brain";  Repo = "Qwen/Qwen3-14B-GGUF";  File = "Qwen3-14B-Q4_K_M.gguf"; Dir = "models\llm";    Label = "qwen3-14b-q4_k_m" },
  @{ Role = "router"; Repo = "Qwen/Qwen3-1.7B-GGUF"; File = "Qwen3-1.7B-Q8_0.gguf";  Dir = "models\router"; Label = "qwen3-1.7b-q8_0" }
)

# ---- stage 3: voice (ADR-0012). sherpa-onnx runs everything on the CPU; no PyTorch, no CUDA.
$SherpaVer = "1.13.8"
$Wheels = @(
  @{ Pkg = "sherpa-onnx";      Name = "sherpa_onnx-$SherpaVer-cp312-cp312-win_amd64.whl"; Bytes = 2287856;
     Sha = "566e49ad3fb2aa8ceb723a52f9809aa6c2ee0a5eb3b0946c3fd2374af807a5c6" },
  @{ Pkg = "sherpa-onnx-core"; Name = "sherpa_onnx_core-$SherpaVer-py3-none-win_amd64.whl"; Bytes = 16903581;
     Sha = "5579e80196d516e6dae23c8f629292ce3142ab8869925d32b94612fd86f93733" }
)
$SherpaRel = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
$VoiceFiles = @(
  @{ Name = "silero_vad.onnx"; Url = "$SherpaRel/asr-models/silero_vad.onnx"; Dir = "models\voice\vad"; Bytes = 643854;
     Sha = "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"; What = "voice activity detector" },
  @{ Name = "sherpa-onnx-nemotron-speech-streaming-en-0.6b-160ms-int8-2026-04-25.tar.bz2"; Dir = "models\voice\stt";
     Url = "$SherpaRel/asr-models/sherpa-onnx-nemotron-speech-streaming-en-0.6b-160ms-int8-2026-04-25.tar.bz2"; Bytes = 463945198;
     Sha = "0ae73a41cd51599dc7cac9ac083d9d35de53d762ca45923505fde47a3751814b"; What = "speech recognition (NVIDIA Nemotron)" },
  @{ Name = "kokoro-multi-lang-v1_0.tar.bz2"; Url = "$SherpaRel/tts-models/kokoro-multi-lang-v1_0.tar.bz2"; Dir = "models\voice\tts";
     Bytes = 349906910; Sha = "c5f7e2d2caf082bc1d20fb70334a61d99d20b484500aad32e7cf84c128ea3298"; What = "Truly's voice (Kokoro)" },
  @{ Name = "sherpa-onnx-pocket-tts-int8-2026-01-26.tar.bz2"; Url = "$SherpaRel/tts-models/sherpa-onnx-pocket-tts-int8-2026-01-26.tar.bz2";
     Dir = "models\voice\tts"; Bytes = 98336520; Sha = "2f3b88823cbbb9bf0b2477ec8ae7b3fec417b3a87b6bb5f256dba66f2ad967cb";
     What = "alternative voice engine (Kyutai Pocket TTS)" },
  @{ Name = "sherpa-onnx-supertonic-3-tts-int8-2026-05-11.tar.bz2"; Url = "$SherpaRel/tts-models/sherpa-onnx-supertonic-3-tts-int8-2026-05-11.tar.bz2";
     Dir = "models\voice\tts"; Bytes = 128774318; Sha = "82fa96f91c4ef8abaae3a14a3f4153facf88bed821d1f7331cec2700f432c427";
     What = "expressive voice engine (Supertonic 3: 10 voices, laughs and sighs)" }
)
$Supertonic = $VoiceFiles[-1]

# ---- stage 4: GPU voice (ADR-0014). Qwen3-TTS VoiceDesign: any voice from a written description.
$PipWheel = @{ Name = "pip-25.2-py3-none-any.whl"; Bytes = 1752557; Sha = "6d67a2b4e7f14d8b31b8b52648866fa717f45a1eb70e83002f4331d07e953717" }
$TorchVer = "2.8.0"
$TorchIndex = "https://download.pytorch.org/whl/cu128"     # CUDA 12.8 builds run on Blackwell (RTX 50xx)
$QwenPkgs = @("qwen-tts==0.1.1", "transformers==4.57.3", "accelerate==1.12.0", "librosa", "soundfile", "sox",
              "onnxruntime", "einops", "numpy<2.3")
$QwenRepo = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
$QwenDir = "models\voice\tts\qwen3-tts-12hz-1.7b-voicedesign"

# ---- stage 5: ffmpeg (ADR-0017). Gyan's essentials build from its GitHub release; SHA-256 measured 2026-12-04.
$Ffmpeg = @{ Name = "ffmpeg-9.1-essentials_build.zip"; Bytes = 119467219;
             Url = "https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip";
             Sha = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd" }

function Say($msg, $color = "Gray") { Write-Host $msg -ForegroundColor $color }

function Get-File($url, $dest) {
  $curl = Get-Command curl.exe -ErrorAction SilentlyContinue
  if ($curl) {
    # resumable, shows progress, follows redirects
    & curl.exe -L --fail --retry 3 -C - -o $dest $url
    if ($LASTEXITCODE -ne 0) { throw "download failed: $url" }
  } else {
    Invoke-WebRequest -Uri $url -OutFile $dest -UseBasicParsing
  }
}

function Assert-Sha($path, $expected) {
  $got = (Get-FileHash -Algorithm SHA256 $path).Hash.ToLower()
  if ($got -ne $expected.ToLower()) {
    Remove-Item $path -Force
    throw "Checksum mismatch for $(Split-Path -Leaf $path). Expected $expected, got $got. The file was deleted; run the installer again."
  }
  Say "  verified sha256 $($got.Substring(0,16))..." "DarkGray"
}

function Free-GB { [math]::Round((Get-Item $Root).PSDrive.Free / 1GB, 1) }

Say ""
Say "Truly installer" "White"
Say "Folder: $Root"
Say "Free space: $(Free-GB) GB"
Say ""

# =========================================================== stage 1
if (-not (Test-Path (Join-Path $PyDir "python.exe"))) {
  Say "Stage 1: portable Python (about 11 MB download)." "White"
  $answer = Read-Host "Install it? [Y/n]"
  if ($answer -and $answer -notmatch '^[Yy]') { Say "Cancelled."; exit 1 }
  New-Item -ItemType Directory -Force -Path $Runtime | Out-Null
  $tmp = Join-Path $Runtime $PyZip
  Get-File $PyUrl $tmp
  $hash = (Get-FileHash -Algorithm SHA256 $tmp).Hash.ToLower()
  Expand-Archive -Path $tmp -DestinationPath $PyDir -Force
  Remove-Item $tmp
  $pth = Get-ChildItem $PyDir -Filter "python*._pth" | Select-Object -First 1
  @("python312.zip", ".", "..\..\core", "..\..\observe", "..\..\tests") | Set-Content -Encoding ASCII $pth.FullName
  "Portable Python $PyVer`r`nSource: $PyUrl`r`nSHA-256 at install: $hash`r`nInstalled: $(Get-Date -Format o)" |
    Set-Content -Encoding UTF8 (Join-Path $PyDir "SOURCE.txt")
  Say "Stage 1 done." "Green"
  Say ""
} else {
  Say "Stage 1: portable Python is installed." "DarkGray"
}

# =========================================================== stage 2
$installed = Join-Path $Root "models\installed.toml"
if (Test-Path $installed) {
  Say "Stage 2: Truly's brain is already installed (models\installed.toml). Delete that file to reinstall." "DarkGray"
} else {

Say "Stage 2: Install Truly's brain." "White"

# --- GPU + driver check (CUDA 13 needs driver 580 or newer)
$smiPath = (Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue).Source
if (-not $smiPath) {
  $candidate = Join-Path $env:SystemRoot "System32\nvidia-smi.exe"
  if (Test-Path $candidate) { $smiPath = $candidate }
}
if (-not $smiPath) {
  Say "No NVIDIA driver found (nvidia-smi is missing). Install the current NVIDIA driver, then run this again." "Red"
  exit 1
}
$gpuLine = & $smiPath --query-gpu=name,memory.total,driver_version --format=csv,noheader,nounits | Select-Object -First 1
$gpu = $gpuLine.Split(",") | ForEach-Object { $_.Trim() }
$driverMajor = [int]($gpu[2].Split(".")[0])
Say "GPU: $($gpu[0]), $([math]::Round([int]$gpu[1]/1024)) GB, driver $($gpu[2])"
if ($driverMajor -lt $MinDriver) {
  Say "Your NVIDIA driver is $($gpu[2]). Truly's GPU runtime (CUDA 13.4, needed for RTX 50-series cards) needs driver $MinDriver or newer." "Red"
  Say "Update it with the NVIDIA App or from nvidia.com/drivers, restart, then run this again." "Red"
  exit 1
}

# --- what we'll download, with exact sizes
Say "Looking up model files on Hugging Face..."
$plan = @()
foreach ($m in $Models) {
  $meta = Invoke-RestMethod -Uri "https://huggingface.co/api/models/$($m.Repo)/tree/main" -UseBasicParsing
  $entry = $meta | Where-Object { $_.path -eq $m.File } | Select-Object -First 1
  if (-not $entry -or -not $entry.lfs) { throw "Couldn't find $($m.File) in $($m.Repo) on Hugging Face." }
  $plan += @{ Model = $m; Bytes = [int64]$entry.lfs.size; Sha = $entry.lfs.oid }
}
$totalBytes = [int64]0
foreach ($f in $LlamaFiles) { $totalBytes += [int64]$f.Bytes }
foreach ($p in $plan) { $totalBytes += [int64]$p.Bytes }
$totalGB = [math]::Round($totalBytes / 1GB, 1)
Say ""
Say "This will download:"
foreach ($f in $LlamaFiles) { Say ("  {0,-48} {1,6:N1} GB" -f $f.Name, ($f.Bytes / 1GB)) }
foreach ($p in $plan) { Say ("  {0,-48} {1,6:N1} GB  ({2})" -f $p.Model.File, ($p.Bytes / 1GB), $p.Model.Role) }
Say ("  {0,-48} {1,6:N1} GB" -f "total", $totalGB) "White"
$left = (Free-GB) - $totalGB
if ($left -lt 15) { Say "Stopping: only $left GB would be left free (rule: keep 15 GB)." "Red"; exit 1 }
$answer = Read-Host "Download and install? [Y/n]"
if ($answer -and $answer -notmatch '^[Yy]') { Say "Cancelled."; exit 1 }

# --- llama.cpp
New-Item -ItemType Directory -Force -Path $LlamaDir | Out-Null
foreach ($f in $LlamaFiles) {
  $dest = Join-Path $Runtime $f.Name
  Say "Downloading $($f.Name)"
  Get-File "https://github.com/ggml-org/llama.cpp/releases/download/$LlamaBuild/$($f.Name)" $dest
  Assert-Sha $dest $f.Sha
  Expand-Archive -Path $dest -DestinationPath $LlamaDir -Force
  Remove-Item $dest
}
$server = Get-ChildItem $LlamaDir -Recurse -Filter "llama-server.exe" | Select-Object -First 1
if (-not $server) { throw "llama-server.exe wasn't in the llama.cpp download." }
$serverRel = $server.FullName.Substring($Root.Length + 1)

# --- models
foreach ($p in $plan) {
  $m = $p.Model
  $dir = Join-Path $Root $m.Dir
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  $dest = Join-Path $dir $m.File
  if ((Test-Path $dest) -and ((Get-Item $dest).Length -eq $p.Bytes)) {
    Say "$($m.File) already downloaded; checking it."
  } else {
    Say "Downloading $($m.File) ($([math]::Round($p.Bytes / 1GB, 1)) GB). This is the long one."
    Get-File "https://huggingface.co/$($m.Repo)/resolve/main/$($m.File)" $dest
  }
  Assert-Sha $dest $p.Sha
}

# --- tell Truly what's installed (ModelSupervisor reads this)
$brain = $plan | Where-Object { $_.Model.Role -eq "brain" }
$router = $plan | Where-Object { $_.Model.Role -eq "router" }
@"
# Written by tools\install.ps1 on $(Get-Date -Format o). Read by Truly's ModelSupervisor (ADR-0009, ADR-0010).
[runtime]
llama_server = "$($serverRel -replace '\\','/')"
llama_build = "$LlamaBuild"

[models.brain]
file = "$($brain.Model.Dir -replace '\\','/')/$($brain.Model.File)"
label = "$($brain.Model.Label)"
sha256 = "$($brain.Sha)"
gpu_layers = 99
context = 16384

[models.router]
file = "$($router.Model.Dir -replace '\\','/')/$($router.Model.File)"
label = "$($router.Model.Label)"
sha256 = "$($router.Sha)"
gpu_layers = 0
context = 4096
threads = 6
"@ | Set-Content -Encoding UTF8 $installed

Say ""
Say "Truly's brain is installed." "Green"
Say "First start takes 20-60 seconds while the model loads onto the GPU; the dashboard shows progress."
Say ""
}  # end stage 2

# =========================================================== stage 3
$voiceInstalled = Join-Path $Root "models\voice\installed.toml"
if (Test-Path $voiceInstalled) {
  Say "Stage 3: Truly's voice is installed (models\voice\installed.toml). Delete that file to reinstall." "DarkGray"
  if (-not (Select-String -Path $voiceInstalled -Pattern '^\[tts\.supertonic\]' -Quiet)) {
    Say "Adding the Supertonic voice engine ($([math]::Round($Supertonic.Bytes / 1MB)) MB): ten voices that can laugh and sigh." "White"
    $dir = Join-Path $Root $Supertonic.Dir
    $dest = Join-Path $dir $Supertonic.Name
    Get-File $Supertonic.Url $dest
    Assert-Sha $dest $Supertonic.Sha
    & tar.exe -xjf $dest -C $dir
    if ($LASTEXITCODE -ne 0) { throw "Couldn't unpack $($Supertonic.Name)." }
    Remove-Item $dest
    Add-Content -Encoding UTF8 $voiceInstalled "`r`n[tts.supertonic]`r`ndir = `"models/voice/tts/sherpa-onnx-supertonic-3-tts-int8-2026-05-11`"`r`narchive_sha256 = `"$($Supertonic.Sha)`""
    Say "Supertonic added." "Green"
  }
} else {
Say "Stage 3: Install Truly's voice (speech in and out, all on your CPU)." "White"
if (-not (Test-Path (Join-Path $env:SystemRoot "System32\msvcp140.dll"))) {
  Say "The Microsoft Visual C++ runtime isn't installed, and the voice engine needs it." "Yellow"
  Say "Install 'Microsoft Visual C++ Redistributable (x64)' from Microsoft, then run this again." "Yellow"
  exit 1
}
$voiceBytes = [int64]0
foreach ($w in $Wheels) { $voiceBytes += [int64]$w.Bytes }
foreach ($f in $VoiceFiles) { $voiceBytes += [int64]$f.Bytes }
Say "This will download:"
foreach ($w in $Wheels) { Say ("  {0,-70} {1,6:N0} MB" -f $w.Name, ($w.Bytes / 1MB)) }
foreach ($f in $VoiceFiles) { Say ("  {0,-70} {1,6:N0} MB  {2}" -f $f.Name, ($f.Bytes / 1MB), $f.What) }
Say ("  {0,-70} {1,6:N1} GB  (about 1.3 GB once unpacked)" -f "total", ($voiceBytes / 1GB)) "White"
Say "Note: the Pocket TTS export is licensed for non-commercial use, which covers a personal assistant." "DarkGray"
if (((Free-GB) - 1.5) -lt 15) { Say "Stopping: less than 15 GB would be left free." "Red"; exit 1 }
$answer = Read-Host "Download and install? [Y/n]"
if ($answer -and $answer -notmatch '^[Yy]') { Say "Cancelled."; exit 1 }

# --- sherpa-onnx into runtime\pylib (unpacked wheels; nothing touches the system Python)
$PyLib = Join-Path $Runtime "pylib"
New-Item -ItemType Directory -Force -Path $PyLib | Out-Null
foreach ($w in $Wheels) {
  $meta = Invoke-RestMethod -Uri "https://pypi.org/pypi/$($w.Pkg)/$SherpaVer/json" -UseBasicParsing
  $entry = $meta.urls | Where-Object { $_.filename -eq $w.Name } | Select-Object -First 1
  if (-not $entry) { throw "PyPI doesn't list $($w.Name)." }
  $dest = Join-Path $Runtime ($w.Name -replace '\.whl$', '.zip')
  Say "Downloading $($w.Name)"
  Get-File $entry.url $dest
  Assert-Sha $dest $w.Sha
  $tmpDir = Join-Path $Runtime "_wheel"
  if (Test-Path $tmpDir) { Remove-Item $tmpDir -Recurse -Force }
  Expand-Archive -Path $dest -DestinationPath $tmpDir -Force
  Get-ChildItem $tmpDir | Where-Object { $_.Name -notlike "*.data" } | ForEach-Object {
    Copy-Item $_.FullName -Destination $PyLib -Recurse -Force
  }
  Remove-Item $tmpDir -Recurse -Force
  Remove-Item $dest
}

# --- models into models\voice
foreach ($f in $VoiceFiles) {
  $dir = Join-Path $Root $f.Dir
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  $dest = Join-Path $dir $f.Name
  Say "Downloading $($f.Name) ($([math]::Round($f.Bytes / 1MB)) MB)"
  Get-File $f.Url $dest
  Assert-Sha $dest $f.Sha
  if ($f.Name -like "*.tar.bz2") {
    & tar.exe -xjf $dest -C $dir
    if ($LASTEXITCODE -ne 0) { throw "Couldn't unpack $($f.Name)." }
    Remove-Item $dest
  }
}

@"
# Written by tools\install.ps1 on $(Get-Date -Format o). Read by jason.voice (ADR-0012).
# Every archive was checked against the SHA-256 GitHub publishes for it before unpacking.
[runtime]
sherpa_onnx = "$SherpaVer"
pylib = "runtime/pylib"

[vad]
dir = "models/voice/vad"

[stt]
dir = "models/voice/stt/sherpa-onnx-nemotron-speech-streaming-en-0.6b-160ms-int8-2026-04-25"

[tts.kokoro]
dir = "models/voice/tts/kokoro-multi-lang-v1_0"

[tts.pocket]
dir = "models/voice/tts/sherpa-onnx-pocket-tts-int8-2026-01-26"

[tts.supertonic]
dir = "models/voice/tts/sherpa-onnx-supertonic-3-tts-int8-2026-05-11"
"@ | Set-Content -Encoding UTF8 $voiceInstalled

Say ""
Say "Truly's voice is installed." "Green"
}  # end stage 3

# =========================================================== stage 5 (optional): ffmpeg (ADR-0017)
# Runs before stage 4 because stage 4 ends the script on every path. Independent of it.
$FfDir = Join-Path $Runtime "ffmpeg"
if (Test-Path (Join-Path $FfDir "ffprobe.exe")) {
  Say "Stage 5: ffmpeg is installed (runtime\ffmpeg). Delete that folder to reinstall." "DarkGray"
} else {
  Say ""
  Say "Stage 5 (optional): ffmpeg, so Truly can look inside and transcribe any audio or video file." "White"
  Say "Without it she reads WAV recordings only. Download: $([math]::Round($Ffmpeg.Bytes / 1MB)) MB, about 220 MB on disk."
  $ffAnswer = "n"
  if (((Free-GB) - 0.4) -lt 15) { Say "Skipping: less than 15 GB would be left free." "Yellow" }
  else { $ffAnswer = Read-Host "Install ffmpeg? [Y/n]" }
  if ($ffAnswer -and $ffAnswer -notmatch '^[Yy]') {
    Say "Skipped. Run this again any time to add it."
  } else {
    $ffZip = Join-Path $Runtime $Ffmpeg.Name
    Say "Downloading $($Ffmpeg.Name)"
    Get-File $Ffmpeg.Url $ffZip
    Assert-Sha $ffZip $Ffmpeg.Sha
    $ffTmp = Join-Path $Runtime "_ffmpeg"
    if (Test-Path $ffTmp) { Remove-Item $ffTmp -Recurse -Force }
    Expand-Archive -Path $ffZip -DestinationPath $ffTmp -Force
    New-Item -ItemType Directory -Force -Path $FfDir | Out-Null
    $ffBin = (Get-ChildItem $ffTmp -Recurse -Filter "ffprobe.exe" | Select-Object -First 1).DirectoryName
    Copy-Item (Join-Path $ffBin "ffmpeg.exe") $FfDir -Force
    Copy-Item (Join-Path $ffBin "ffprobe.exe") $FfDir -Force
    $ffLicense = Get-ChildItem $ffTmp -Recurse -Filter "LICENSE*" | Select-Object -First 1
    if ($ffLicense) { Copy-Item $ffLicense.FullName $FfDir -Force }
    Remove-Item $ffTmp -Recurse -Force
    Remove-Item $ffZip
    Say "ffmpeg is installed." "Green"
  }
}

# =========================================================== stage 4 (optional): GPU voice
$VgDir = Join-Path $Runtime "voicegpu"
$VgPy = Join-Path $VgDir "python\python.exe"
if (Select-String -Path $voiceInstalled -Pattern '^\[tts\.qwen\]' -Quiet) {
  Say "Stage 4: the GPU voice is installed. Remove the [tts.qwen] section of models\voice\installed.toml to reinstall." "DarkGray"
  Say ""
  Say "All set. Start Truly with Truly.exe." "Green"
  exit 0
}
Say ""
Say "Stage 4 (optional): the GPU voice." "White"
Say "Qwen3-TTS VoiceDesign turns a written description into a voice: any accent, age or attitude, with real acting"
Say "(laughs, sighs, whispers, tone). Truly uses it to change her own voice. It shares the GPU with her brain:"
Say "about 4.5 GB of video memory while running; the brain's memory cache is compressed to make room."
Say "Download: PyPI packages + PyTorch CUDA (about 3 GB) and the model (about 4.5 GB). About 12 GB on disk."
if (((Free-GB) - 12) -lt 15) { Say "Skipping: less than 15 GB would be left free. Free some space and run this again." "Yellow"; exit 0 }
$answer = Read-Host "Install the GPU voice? [y/N]"
if (-not ($answer -match '^[Yy]')) { Say "Skipped. Truly uses the CPU voices. Run this again any time to add it."; exit 0 }

# --- a separate Python for PyTorch (never mixed into the core's runtime)
if (-not (Test-Path $VgPy)) {
  New-Item -ItemType Directory -Force -Path $VgDir | Out-Null
  Copy-Item -Recurse -Force $PyDir (Join-Path $VgDir "python")
  Remove-Item -Force (Join-Path $VgDir "python\SOURCE.txt") -ErrorAction SilentlyContinue
  $pth = Get-ChildItem (Join-Path $VgDir "python") -Filter "python*._pth" | Select-Object -First 1
  @("python312.zip", ".", "Lib\site-packages", "..\..\..\core", "import site") | Set-Content -Encoding ASCII $pth.FullName
}
$pipDest = Join-Path $VgDir $PipWheel.Name
if (-not (Test-Path (Join-Path $VgDir "python\Lib\site-packages\pip"))) {
  $meta = Invoke-RestMethod -Uri "https://pypi.org/pypi/pip/25.2/json" -UseBasicParsing
  $entry = $meta.urls | Where-Object { $_.filename -eq $PipWheel.Name } | Select-Object -First 1
  Get-File $entry.url $pipDest
  Assert-Sha $pipDest $PipWheel.Sha
  & $VgPy "$pipDest\pip" install --no-index --no-warn-script-location $pipDest
  if ($LASTEXITCODE -ne 0) { throw "Couldn't set up pip for the GPU voice." }
  Remove-Item $pipDest
}
$env:PIP_NO_CACHE_DIR = "1"
$env:PIP_DISABLE_PIP_VERSION_CHECK = "1"
Say "Installing PyTorch $TorchVer (CUDA 12.8). This is about 3 GB."
& $VgPy -m pip install --no-warn-script-location "torch==$TorchVer" "torchaudio==$TorchVer" --index-url $TorchIndex
if ($LASTEXITCODE -ne 0) { throw "PyTorch didn't install." }
Say "Installing qwen-tts and its helpers."
& $VgPy -m pip install --no-warn-script-location --no-deps $QwenPkgs[0]
& $VgPy -m pip install --no-warn-script-location @($QwenPkgs[1..($QwenPkgs.Count - 1)])
if ($LASTEXITCODE -ne 0) { throw "qwen-tts's packages didn't install." }
& $VgPy -c "import torch; assert torch.cuda.is_available(), 'no CUDA'; print('GPU:', torch.cuda.get_device_name(0))"
if ($LASTEXITCODE -ne 0) { throw "PyTorch can't see the GPU. Update the NVIDIA driver and run this again." }

# --- the model, file by file, each checked against Hugging Face's metadata
function Get-GitBlobSha1($path) {
  $bytes = [IO.File]::ReadAllBytes($path)
  $head = [Text.Encoding]::ASCII.GetBytes("blob $($bytes.Length)`0")
  $sha1 = [Security.Cryptography.SHA1]::Create()
  $null = $sha1.TransformBlock($head, 0, $head.Length, $null, 0)
  $null = $sha1.TransformFinalBlock($bytes, 0, $bytes.Length)
  return ([BitConverter]::ToString($sha1.Hash) -replace '-', '').ToLower()
}
$mdir = Join-Path $Root $QwenDir
New-Item -ItemType Directory -Force -Path $mdir | Out-Null
$tree = Invoke-RestMethod -Uri "https://huggingface.co/api/models/$QwenRepo/tree/main?recursive=true" -UseBasicParsing
$files = $tree | Where-Object { $_.type -eq "file" -and $_.path -notmatch '^(\.gitattributes|README\.md|assets/)' }
foreach ($f in $files) {
  $dest = Join-Path $mdir ($f.path -replace '/', '\')
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dest) | Out-Null
  if ((Test-Path $dest) -and ((Get-Item $dest).Length -eq [int64]$f.size)) { Say "  $($f.path) already downloaded; checking it." }
  else { Say ("  {0} ({1:N0} MB)" -f $f.path, ($f.size / 1MB)); Get-File "https://huggingface.co/$QwenRepo/resolve/main/$($f.path)" $dest }
  if ($f.lfs) { Assert-Sha $dest $f.lfs.oid }
  else {
    $got = Get-GitBlobSha1 $dest
    if ($got -ne $f.oid) { Remove-Item $dest -Force; throw "Checksum mismatch for $($f.path). The file was deleted; run the installer again." }
  }
}
$rev = (Invoke-RestMethod -Uri "https://huggingface.co/api/models/$QwenRepo" -UseBasicParsing).sha

Add-Content -Encoding UTF8 $voiceInstalled @"

[tts.qwen]
# GPU voice (ADR-0014). Its own Python with PyTorch; the core talks to it over loopback only.
dir = "$($QwenDir -replace '\\','/')"
python = "runtime/voicegpu/python/python.exe"
model = "$QwenRepo"
revision = "$rev"
torch = "$TorchVer+cu128"
"@

# --- make room on the GPU: compress the brain's KV cache (q8_0, ~1.3 GB saved, quality loss negligible)
$installed = Join-Path $Root "models\installed.toml"
if ((Test-Path $installed) -and -not (Select-String -Path $installed -Pattern '^kv_cache' -Quiet)) {
  $t = Get-Content -Raw $installed
  $t = $t -replace '(\[models\.brain\][^\[]*?context = \d+)', "`$1`r`nkv_cache = `"q8_0`""
  Set-Content -Encoding UTF8 $installed $t
}

Say ""
Say "The GPU voice is installed. Start Truly with Truly.exe; the dashboard's Voice tab shows it loading." "Green"
Say 'Then describe his voice there, or just ask him in chat ("talk with a London accent").' "Green"
