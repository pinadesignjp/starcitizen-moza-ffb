<#
.SYNOPSIS
  One-time setup for starcitizen-moza-ffb. Safe to run again: it only redoes what is missing.

.DESCRIPTION
  1. Checks Python (3.10+).
  2. Installs the Python packages (requirements.txt).
  3. Downloads the telemetry schema (sc_telemetry_v1.proto) from SpartanWolf723/sc-telemetry-api
     and generates the Python stubs from it. The schema is not part of this repo.
  4. Remembers where MOZA_SDK.dll is (user environment variable MOZA_SDK_DLL).
  5. Turns on Star Citizen's local telemetry for LIVE 4.10 (user environment variable
     GRPC_CLIENT_SERVER_ENABLED=true).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\setup.ps1
  powershell -ExecutionPolicy Bypass -File .\setup.ps1 -MozaDll "C:\MOZA_SDK\x64-release\bin\MOZA_SDK.dll"
  powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Force      # re-download schema, regenerate stubs
#>
param(
    [string]$MozaDll = "",
    [switch]$Force,
    [switch]$SkipGameSetup
)

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot
$ProtoUrl = "https://raw.githubusercontent.com/SpartanWolf723/sc-telemetry-api/main/sc_telemetry_v1.proto"
$ProtoFile = "sc_telemetry_v1.proto"

function Resolve-MozaDll($p) {
    # Accept the DLL itself or the folder holding it. Returns the full DLL path, or $null.
    if (-not $p) { return $null }
    $p = $p.Trim().Trim('"')
    if (Test-Path -LiteralPath $p -PathType Container) {
        $candidate = Join-Path $p "MOZA_SDK.dll"
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return (Resolve-Path -LiteralPath $candidate).Path }
        return $null
    }
    if ((Test-Path -LiteralPath $p -PathType Leaf) -and ($p -like "*.dll")) { return (Resolve-Path -LiteralPath $p).Path }
    return $null
}

function Step($text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
function Ok($text) { Write-Host "   OK  $text" -ForegroundColor Green }
function Warn($text) { Write-Host "   !!  $text" -ForegroundColor Yellow }
function Fail($text) { Write-Host "   XX  $text" -ForegroundColor Red; exit 1 }

# ---------------------------------------------------------------- 1. Python
Step "Python"
$py = $null
if (Get-Command py -ErrorAction SilentlyContinue) { $py = "py" }
elseif (Get-Command python -ErrorAction SilentlyContinue) { $py = "python" }
if (-not $py) { Fail "Python not found. Install Python 3.12 from python.org (tick 'Add python.exe to PATH'), then run this again." }
$ver = & $py -c "import sys; print('%d.%d' % sys.version_info[:2])"
$parts = $ver.Split(".")
if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 10)) {
    Fail "Python $ver is too old. Install Python 3.10 or newer (3.12 is what this was tested with)."
}
Ok "Python $ver ($py)"

# ---------------------------------------------------------------- 2. Packages
Step "Python packages (grpcio, grpcio-tools, protobuf)"
& $py -m pip install --disable-pip-version-check -q -r requirements.txt
if ($LASTEXITCODE -ne 0) { Fail "pip install failed (see the messages above)." }
Ok "installed"

# ---------------------------------------------------------------- 3. Telemetry schema + stubs
Step "Telemetry schema"
if ($Force -or -not (Test-Path $ProtoFile)) {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    try {
        Invoke-WebRequest -Uri $ProtoUrl -OutFile $ProtoFile -UseBasicParsing
        Ok "downloaded $ProtoFile from SpartanWolf723/sc-telemetry-api"
    } catch {
        Fail "Could not download the schema ($($_.Exception.Message)). Download sc_telemetry_v1.proto by hand from https://github.com/SpartanWolf723/sc-telemetry-api into this folder and run this again."
    }
} else {
    Ok "$ProtoFile already here (use -Force to re-download)"
}
if ($Force -or -not (Test-Path "sc_telemetry_v1_pb2.py") -or -not (Test-Path "sc_telemetry_v1_pb2_grpc.py")) {
    & $py -m grpc_tools.protoc -I. --python_out=. --grpc_python_out=. $ProtoFile
    if ($LASTEXITCODE -ne 0) { Fail "Generating the Python stubs failed (see the messages above)." }
    Ok "generated sc_telemetry_v1_pb2.py and sc_telemetry_v1_pb2_grpc.py"
} else {
    Ok "Python stubs already generated (use -Force to regenerate)"
}

# ---------------------------------------------------------------- 4. MOZA SDK location
Step "MOZA SDK (MOZA_SDK.dll)"
$current = [Environment]::GetEnvironmentVariable("MOZA_SDK_DLL", "User")
$currentDll = Resolve-MozaDll $current
if (-not $MozaDll -and $currentDll) {
    if ($currentDll -ne $current) {      # saved as a folder earlier: store the DLL path instead
        [Environment]::SetEnvironmentVariable("MOZA_SDK_DLL", $currentDll, "User")
    }
    Ok "MOZA_SDK_DLL = $currentDll"
} else {
    if ($current -and -not $currentDll) { Warn "saved MOZA_SDK_DLL doesn't point at MOZA_SDK.dll: $current" }
    if (-not $MozaDll) {
        Write-Host "   Download the MOZA Flight SDK from https://mozaracing.com/pages/sdk and unzip it."
        Write-Host "   Then paste the path to MOZA_SDK.dll, or to the folder it's in (...\MOZA_SDK\x64-release\bin)."
        Write-Host "   Leave empty to skip for now (the bench and game script need it later)."
        $MozaDll = Read-Host "   Path"
    }
    $MozaDll = $MozaDll.Trim().Trim('"')
    $resolved = Resolve-MozaDll $MozaDll
    if (-not $MozaDll) {
        Warn "skipped - set it later by running this again"
    } elseif (-not $resolved) {
        Warn "no MOZA_SDK.dll at: $MozaDll - run this again with the right path"
    } else {
        [Environment]::SetEnvironmentVariable("MOZA_SDK_DLL", $resolved, "User")
        $env:MOZA_SDK_DLL = $resolved
        Ok "MOZA_SDK_DLL = $resolved (saved for your Windows user)"
    }
}

# ---------------------------------------------------------------- 5. Star Citizen telemetry (LIVE 4.10)
if (-not $SkipGameSetup) {
    Step "Star Citizen local telemetry (LIVE 4.10)"
    $grpc = [Environment]::GetEnvironmentVariable("GRPC_CLIENT_SERVER_ENABLED", "User")
    if ($grpc -eq "true") {
        Ok "GRPC_CLIENT_SERVER_ENABLED = true"
    } else {
        Write-Host "   LIVE 4.10 serves telemetry only when the user environment variable"
        Write-Host "   GRPC_CLIENT_SERVER_ENABLED is 'true'. Setting it changes nothing else."
        $answer = Read-Host "   Set it now? [Y/n]"
        if ($answer -eq "" -or $answer -match "^[Yy]") {
            [Environment]::SetEnvironmentVariable("GRPC_CLIENT_SERVER_ENABLED", "true", "User")
            Ok "set. FULLY quit the RSI Launcher (tray icon -> Quit) and start it again so the game sees it."
        } else {
            Warn "not set - in-game effects won't work on LIVE 4.10 until it is"
        }
    }
}

# ---------------------------------------------------------------- Done
Step "Done"
Write-Host "   1. Start MOZA Cockpit (it must be running - without it the base accepts commands but makes no force)."
Write-Host "   2. Try the effects without the game:   py ffb_bench.py --scale 0.5"
Write-Host "   3. In game (spawned in a ship):         py gear_ffb.py"
Write-Host ""
Write-Host "   IMPORTANT: close this terminal and open a NEW one before step 2." -ForegroundColor Yellow
Write-Host "   Settings saved by this script only reach terminal windows opened after it."
