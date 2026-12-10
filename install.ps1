# =============================================================================
# Delilah Windows 10/11 One-Line Installer (PowerShell)
#
# Run in PowerShell:
#   irm https://raw.githubusercontent.com/DaWei8/Delilah/main/install.ps1 | iex
#
# Or from a downloaded folder:
#   powershell -ExecutionPolicy Bypass -File .\install.ps1
#
# Personal data lives strictly in %APPDATA%\Delilah and %LOCALAPPDATA%\Delilah\Cache.
# =============================================================================
param(
    [string]$Repo = $(if ($env:DELILAH_REPO) { $env:DELILAH_REPO } else { "DaWei8/Delilah" }),
    [string]$Branch = $(if ($env:DELILAH_BRANCH) { $env:DELILAH_BRANCH } else { "main" }),
    [string]$InstallDir = $(if ($env:DELILAH_DIR) { $env:DELILAH_DIR } else { Join-Path $env:LOCALAPPDATA "Delilah\app" })
)

$ErrorActionPreference = "Stop"

Write-Host "==> Delilah Windows Installer" -ForegroundColor Cyan

# 1. Ensure Python 3.11+ is available
function Find-Python {
    foreach ($cmd in @("py -3.11", "py -3.12", "py -3", "python")) {
        try {
            $parts = $cmd.Split(" ")
            $exe = $parts[0]
            $args = if ($parts.Length -gt 1) { $parts[1..($parts.Length-1)] + @("-c", "import sys; print(sys.executable, sys.version_info[:2])") } else { @("-c", "import sys; print(sys.executable, sys.version_info[:2])") }
            $out = & $exe @args 2>$null
            if ($LASTEXITCODE -eq 0 -and $out -match "\((3), (1[0-3])\)") {
                return ($out -replace "\s*\(3, \d+\)\s*$", "").Trim()
            }
        } catch {}
    }
    return $null
}

$PythonExe = Find-Python
if (-not $PythonExe) {
    Write-Host "==> Python 3.11 not found. Installing via winget..." -ForegroundColor Yellow
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        winget install -e --id Python.Python.3.11 --accept-package-agreements --accept-source-agreements
        $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
        $PythonExe = Find-Python
    }
    if (-not $PythonExe) {
        Write-Error "Please install Python 3.11 from https://www.python.org/downloads/ (check 'Add Python to PATH') and re-run."
    }
}
Write-Host "    Python: $PythonExe" -ForegroundColor Green

# 2. Optional FFmpeg via winget (for meetings & audio playback)
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Write-Host "==> Installing FFmpeg via winget..." -ForegroundColor Yellow
        try {
            winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements | Out-Null
        } catch {
            Write-Host "    Skipping FFmpeg auto-install (you can install it later)." -ForegroundColor DarkGray
        }
    }
}

# 3. Acquire Delilah source (local checkout or GitHub download)
$ScriptDir = if ($PSScriptRoot) { $PSScriptRoot } else { "" }
if ($ScriptDir -and (Test-Path (Join-Path $ScriptDir "assistant.py"))) {
    $InstallDir = $ScriptDir
    Write-Host "==> Using existing folder: $InstallDir" -ForegroundColor Green
} else {
    New-Item -ItemType Directory -Force -Path (Split-Path $InstallDir -Parent) | Out-Null
    $ZipUrl = "https://github.com/$Repo/archive/refs/heads/$Branch.zip"
    $TmpZip = Join-Path $env:TEMP "delilah-main.zip"
    $TmpExt = Join-Path $env:TEMP "delilah-extract"
    Write-Host "==> Downloading Delilah from $ZipUrl ..." -ForegroundColor Cyan
    Invoke-WebRequest -Uri $ZipUrl -OutFile $TmpZip -UseBasicParsing
    if (Test-Path $TmpExt) { Remove-Item -Recurse -Force $TmpExt }
    Expand-Archive -Path $TmpZip -DestinationPath $TmpExt -Force
    $Inner = Get-ChildItem -Directory $TmpExt | Select-Object -First 1
    if (-not $Inner) { Write-Error "Download archive was empty." }
    if (Test-Path $InstallDir) {
        # Preserve .venv and models if re-running installer
        Get-ChildItem -Path $Inner.FullName -Force | ForEach-Object {
            Copy-Item -Path $_.FullName -Destination $InstallDir -Recurse -Force
        }
    } else {
        Move-Item -Path $Inner.FullName -Destination $InstallDir
    }
    Remove-Item -Force $TmpZip -ErrorAction SilentlyContinue
    Remove-Item -Recurse -Force $TmpExt -ErrorAction SilentlyContinue
    Write-Host "    Installed to: $InstallDir" -ForegroundColor Green
}

# 4. Create Python virtual environment & install dependencies
$VenvDir = Join-Path $InstallDir ".venv"
$VenvPy = Join-Path $VenvDir "Scripts\python.exe"
$VenvPyW = Join-Path $VenvDir "Scripts\pythonw.exe"

if (-not (Test-Path $VenvPy)) {
    Write-Host "==> Creating virtual environment..." -ForegroundColor Cyan
    & $PythonExe -m venv $VenvDir
}

Write-Host "==> Installing Python packages (using prebuilt Windows CPU wheels)..." -ForegroundColor Cyan
& $VenvPy -m pip install --upgrade pip setuptools wheel --quiet
$ReqFile = Join-Path $InstallDir "requirements.txt"
if (Test-Path $ReqFile) {
    # Skip Linux-only packages on Windows cleanly
    $WinReqs = Join-Path $env:TEMP "delilah-win-reqs.txt"
    Get-Content $ReqFile | Where-Object { $_ -notmatch "^\s*(pygobject|dbus-python|evdev|python-xlib|livekit)\b" } | Set-Content $WinReqs
    & $VenvPy -m pip install --prefer-binary --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu -r $WinReqs
    Remove-Item -Force $WinReqs -ErrorAction SilentlyContinue
}
# Windows-native extras: WASAPI meeting loopback + fast process monitor
& $VenvPy -m pip install --prefer-binary psutil pyaudiowpatch --quiet

# 5. Seed user config with GitHub repo for 1-click updates in Hub -> Settings
$ConfigDir = Join-Path $env:APPDATA "Delilah"
New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null
$ConfigToml = Join-Path $ConfigDir "config.toml"
if (-not (Test-Path $ConfigToml)) {
    Set-Content -Path $ConfigToml -Value "github_repo = `"$Repo`"`r`nupdate_channel = `"latest`"`r`n"
}

# 6. Create Start Menu & Desktop shortcuts (launch silently via pythonw.exe)
function New-Shortcut($Path, $Target, $Args, $WorkDir, $Desc) {
    $ws = New-Object -ComObject WScript.Shell
    $sc = $ws.CreateShortcut($Path)
    $sc.TargetPath = $Target
    $sc.Arguments = $Args
    $sc.WorkingDirectory = $WorkDir
    $sc.Description = $Desc
    $sc.Save()
}

$StartMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Delilah"
$StartupDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup"
New-Item -ItemType Directory -Force -Path $StartMenu | Out-Null
New-Item -ItemType Directory -Force -Path $StartupDir | Out-Null
$Desktop = [Environment]::GetFolderPath("Desktop")

$PyLaunch = if (Test-Path $VenvPyW) { $VenvPyW } else { $VenvPy }
New-Shortcut (Join-Path $StartMenu "Delilah.lnk") $PyLaunch "`"$(Join-Path $InstallDir 'assistant.py')`"" $InstallDir "Delilah Local Voice Assistant"
New-Shortcut (Join-Path $StartMenu "Delilah Hub.lnk") $PyLaunch "`"$(Join-Path $InstallDir 'hub.py')`"" $InstallDir "Delilah Hub Dashboard"
New-Shortcut (Join-Path $Desktop "Delilah.lnk") $PyLaunch "`"$(Join-Path $InstallDir 'assistant.py')`"" $InstallDir "Delilah Local Voice Assistant"
New-Shortcut (Join-Path $StartupDir "Delilah.lnk") $PyLaunch "`"$(Join-Path $InstallDir 'assistant.py')`"" $InstallDir "Delilah Local Voice Assistant"

Write-Host ""
Write-Host "Delilah is installed!" -ForegroundColor Green
Write-Host "  - Double-click 'Delilah' on your Desktop or Start Menu to launch."
Write-Host "  - Auto-starts silently on Windows login (remove from Startup folder anytime)."
Write-Host "  - On first launch, Delilah Hub opens to download the local AI models."
Write-Host "  - Personal data stays 100% local in: $ConfigDir"
