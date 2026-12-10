# PIA Bank Statement kit - installer / updater for Windows (PowerShell 5+). No admin rights needed.
#   powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://raw.githubusercontent.com/alextran8320/pia-bank-statement/main/install.ps1 | iex"
# Idempotent: re-run to update. Installs into %USERPROFILE%\.pia-statement-agent
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Repo    = if ($env:PIA_STMT_REPO) { $env:PIA_STMT_REPO } else { 'alextran8320/pia-bank-statement' }
$Ref     = if ($env:PIA_STMT_REF)  { $env:PIA_STMT_REF }  else { 'main' }
$HomeDir = if ($env:PIA_STMT_HOME) { $env:PIA_STMT_HOME } else { Join-Path $env:USERPROFILE '.pia-statement-agent' }
$Kit = Join-Path $HomeDir 'kit'; $Venv = Join-Path $HomeDir 'venv'; $Bin = Join-Path $HomeDir 'bin'
function Say($m) { [Console]::Error.WriteLine("[pia-stmt] $m") }

# 1) uv (fetches its own Python if the machine has none)
$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
foreach ($c in @("$env:USERPROFILE\.local\bin\uv.exe", "$env:USERPROFILE\.cargo\bin\uv.exe")) {
  if (-not $uv -and (Test-Path $c)) { $uv = $c }
}
if (-not $uv) {
  Say 'installing uv (Python manager)...'
  $env:UV_NO_MODIFY_PATH = '1'
  Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
  $uv = "$env:USERPROFILE\.local\bin\uv.exe"
}

# 2) kit source: GitHub zip, or a local folder (PIA_STMT_SRC) for offline installs
New-Item -ItemType Directory -Force -Path $HomeDir | Out-Null
if ($env:PIA_STMT_SRC) { $Src = $env:PIA_STMT_SRC } else {
  $Tmp = Join-Path $env:TEMP ("pia-stmt-" + [guid]::NewGuid())
  New-Item -ItemType Directory -Force -Path $Tmp | Out-Null
  Say "downloading $Repo@$Ref..."
  Invoke-WebRequest -UseBasicParsing "https://codeload.github.com/$Repo/zip/$Ref" -OutFile "$Tmp\kit.zip"
  Expand-Archive -Force "$Tmp\kit.zip" -DestinationPath $Tmp
  $Src = (Get-ChildItem -Directory $Tmp | Select-Object -First 1).FullName
}
$New = "$Kit.new"
if (Test-Path $New) { Remove-Item -Recurse -Force $New }
New-Item -ItemType Directory -Force -Path $New | Out-Null
Copy-Item -Recurse (Join-Path $Src 'skills') $New
Copy-Item (Join-Path $Src 'VERSION') $New
if (Test-Path (Join-Path $Src 'assistant\rules.md')) {
  New-Item -ItemType Directory -Force -Path "$New\assistant" | Out-Null
  Copy-Item (Join-Path $Src 'assistant\rules.md') "$New\assistant\"
}
if (Test-Path $Kit) { Remove-Item -Recurse -Force $Kit }
Move-Item $New $Kit

# 3) private Python env (+ Windows OCR bindings)
$py = Join-Path $Venv 'Scripts\python.exe'
if (-not (Test-Path $py)) { & $uv venv -q --python 3.12 $Venv }
Say 'installing libraries...'
& $uv pip install -q --python $py pymupdf openpyxl numpy pillow winocr
if ($LASTEXITCODE -ne 0) { throw 'library install failed' }

# 4) fixed launcher: %USERPROFILE%\.pia-statement-agent\bin\stmt.cmd
New-Item -ItemType Directory -Force -Path $Bin | Out-Null
$launcher = "@echo off`r`nset PYTHONUTF8=1`r`nset PYTHONIOENCODING=utf-8`r`nset PYTHONWARNINGS=ignore`r`n`"$py`" `"$Kit\skills\pia-bank-statement\scripts\tcb.py`" %*`r`n"
[IO.File]::WriteAllText((Join-Path $Bin 'stmt.cmd'), $launcher, (New-Object Text.ASCIIEncoding))

# 5) register the skills in PIA Cowork when run from inside it
if ($env:AIONUI_HELPER_BIN -and (Test-Path $env:AIONUI_HELPER_BIN)) {
  foreach ($s in @('pia-bank-statement', 'pia-statement-feedback')) {
    $json = @{ skill_path = (Join-Path $Kit "skills\$s") } | ConvertTo-Json -Compress
    $json | & $env:AIONUI_HELPER_BIN config skills import 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { Say "skill $s registered in PIA Cowork" }
    else { Say "skill $s: could not register automatically (the assistant still works via 'stmt guide')" }
  }
}

# 6) Windows OCR language check (printed/scanned PDFs). English is enough for T24 tables.
try {
  $langs = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag }
  Say ("Windows OCR languages: " + ($langs -join ', '))
  if (-not ($langs | Where-Object { $_ -like 'vi*' })) {
    Say "tip: for better Vietnamese OCR an admin can run: Add-WindowsCapability -Online -Name 'Language.OCR~~~vi-VN~0.0.1.0'"
  }
} catch { Say 'could not query Windows OCR languages' }

& (Join-Path $Bin 'stmt.cmd') version
