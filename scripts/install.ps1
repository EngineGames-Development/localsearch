# localsearch one-click installer for Windows. Safe to run again (every step checks first).
# Started by install.cmd. Writes install-log.txt next to this project for troubleshooting;
# the log holds only versions, statuses and test results - no file names or contents.

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # much faster Invoke-WebRequest
$root = Split-Path -Parent $PSScriptRoot
$log = Join-Path $root "install-log.txt"
$data = Join-Path $env:LOCALAPPDATA "localsearch"
Set-Location $root
# winget and other tools print UTF-16/OEM text; make everything UTF-8 so the log stays readable.
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$OutputEncoding = [Text.Encoding]::UTF8
"localsearch install $(Get-Date -Format s)" | Out-File $log -Encoding utf8

function Say($msg, $color = "Cyan") { Write-Host "`n== $msg" -ForegroundColor $color; "== $msg" | Out-File $log -Append -Encoding utf8 }
function Note($msg) { Write-Host "   $msg"; "   $msg" | Out-File $log -Append -Encoding utf8 }
function Run($exe, [string[]]$argv) {
    # Runs a command, mirrors its output to the log, returns the exit code (never throws).
    $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    & $exe @argv 2>&1 | ForEach-Object { "$_" } | Tee-Object -FilePath $log -Append | Out-Host
    $code = $LASTEXITCODE; $ErrorActionPreference = $old
    return $code
}

# 1. uv (Python package manager; also downloads Python itself if needed)
Say "1/7  uv"
$env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Note "installing uv..."
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}
Note (uv --version)

# 2. Tesseract OCR (German text in images and scans). Optional: falls back to RapidOCR.
Say "2/7  Tesseract OCR"
function Find-Tesseract {
    $c = Get-Command tesseract -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    $paths = @("$env:ProgramFiles\Tesseract-OCR\tesseract.exe", "${env:ProgramFiles(x86)}\Tesseract-OCR\tesseract.exe",
               "$env:LOCALAPPDATA\Programs\Tesseract-OCR\tesseract.exe")
    # The UB Mannheim installer records its folder in the registry.
    foreach ($key in @("HKLM:\SOFTWARE\Tesseract-OCR", "HKCU:\SOFTWARE\Tesseract-OCR", "HKLM:\SOFTWARE\WOW6432Node\Tesseract-OCR")) {
        $dir = (Get-ItemProperty $key -ErrorAction SilentlyContinue).InstallDir
        if ($dir) { $paths += (Join-Path $dir "tesseract.exe") }
    }
    foreach ($p in $paths) { if ($p -and (Test-Path $p)) { return $p } }
    return $null
}
$tess = Find-Tesseract
if (-not $tess -and (Get-Command winget -ErrorAction SilentlyContinue)) {
    Note "installing Tesseract (Windows may ask for permission once)..."
    $code = Run winget @("install", "--id", "UB-Mannheim.TesseractOCR", "-e", "--silent",
                         "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity")
    Note "winget exit code: $code"
    # The setup can still be finishing in the background: wait up to 2 minutes for tesseract.exe.
    for ($i = 0; $i -lt 60 -and -not $tess; $i++) {
        $tess = Find-Tesseract
        if (-not $tess) { Start-Sleep -Seconds 2 }
    }
    if (-not $tess) { Note "Tesseract setup did not finish (permission prompt declined?). Run install.cmd again to retry." }
}
$extras = @("--extra", "tray", "--extra", "heic")
if ($tess) {
    Note "Tesseract: $tess"
    # German + English language files in our own folder: no admin rights, no installer options needed.
    $td = Join-Path $data "tessdata"
    New-Item -ItemType Directory -Force $td | Out-Null
    foreach ($lang in @("deu", "eng", "osd")) {
        $f = Join-Path $td "$lang.traineddata"
        if (-not (Test-Path $f) -or (Get-Item $f).Length -lt 100000) {
            Note "downloading $lang language data..."
            Invoke-WebRequest "https://raw.githubusercontent.com/tesseract-ocr/tessdata/main/$lang.traineddata" -OutFile $f
        }
    }
} else {
    Note "Tesseract not available - using RapidOCR instead (weaker on umlauts)."
    $extras += @("--extra", "ocr")
}

# 3. Python environment and all packages (Python 3.13 from .python-version; uv downloads it if missing,
#    other Python versions on this PC are not touched)
Say "3/7  Python packages"
$null = Run uv @("python", "install", "3.13")
$venvCfg = Join-Path $root ".venv\pyvenv.cfg"
if ((Test-Path $venvCfg) -and -not (Select-String -Path $venvCfg -Pattern "version_info = 3\.13" -Quiet)) {
    Note "removing environment built with another Python version"
    Remove-Item -Recurse -Force (Join-Path $root ".venv")
}
if ((Run uv (@("sync", "--quiet") + $extras)) -ne 0) { throw "uv sync failed - see install-log.txt" }

# 4. Settings: your real Documents and Downloads (also when OneDrive moved them)
Say "4/7  Settings"
New-Item -ItemType Directory -Force $data | Out-Null
$cfg = Join-Path $data "config.toml"
if (-not (Test-Path $cfg)) {
    $docs = [Environment]::GetFolderPath("MyDocuments")
    $dl = (New-Object -ComObject Shell.Application).NameSpace("shell:Downloads").Self.Path
    $roots = @($docs, $dl) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -Unique
    $toml = "roots = [" + (($roots | ForEach-Object { "'" + $_ + "'" }) -join ", ") + "]`n"
    [IO.File]::WriteAllText($cfg, $toml, (New-Object Text.UTF8Encoding $false))
    Note "folders: $($roots.Count) (Documents, Downloads)"
} else {
    Note "keeping existing settings"
}

# 5. Embedding model (downloads once, ~220 MB) + OCR check
Say "5/7  Search model (first time: ~220 MB download)"
$null = Run uv @("run", "--no-sync", "python", "-c",
    "from localsearch.config import Config; from localsearch.embeddings.encoder import get_encoder; c=Config.load(); e=get_encoder(c.embedding_model, c.model_dir); print('model ok, dim', e.dim)")
$null = Run uv @("run", "--no-sync", "localsearch", "status")

# 6. Self-test with the real model and real OCR (results go to install-log.txt)
Say "6/7  Self-test"
$env:LOCALSEARCH_REAL_MODEL = "1"
$testCode = Run uv @("run", "--no-sync", "pytest", "-q", "-p", "no:warnings", "--tb=short")
Remove-Item Env:LOCALSEARCH_REAL_MODEL
if ($testCode -eq 0) { Note "all tests passed" } else { Note "some tests failed (details in install-log.txt)" }

# 7. Start with Windows + start now
Say "7/7  Starting localsearch"
$null = Run uv @("run", "--no-sync", "localsearch", "autostart", "on")
$pyw = Join-Path $root ".venv\Scripts\pythonw.exe"
Start-Process -FilePath $pyw -ArgumentList @("-m", "localsearch", "tray") -WorkingDirectory $root
# Verify it really came up (it runs without a console, so a crash would otherwise be invisible).
$up = $false
for ($i = 0; $i -lt 30 -and -not $up; $i++) {
    Start-Sleep -Seconds 2
    try { $tcp = New-Object Net.Sockets.TcpClient; $tcp.Connect("127.0.0.1", 7700); $up = $tcp.Connected; $tcp.Close() } catch { }
}
$appLog = Join-Path $data "localsearch.log"
if ($up) {
    Note "localsearch is running; the first scan runs in the background"
} else {
    Note "localsearch did not start. Last lines of $appLog :"
    if (Test-Path $appLog) { Get-Content $appLog -Tail 25 | ForEach-Object { Note $_ } }
    throw "tray did not start"
}

Say "Done. Press Ctrl+Shift+Space anywhere to search." "Green"
"finished $(Get-Date -Format s)" | Out-File $log -Append -Encoding utf8
