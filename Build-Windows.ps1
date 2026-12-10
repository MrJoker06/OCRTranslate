[CmdletBinding()]
param(
    [ValidateSet('4', '8', '2')]
    [string]$Profile = '4',

    [string]$PythonExe,

    [string]$Assets,

    [string]$Wheelhouse,

    [string]$TesseractDir,

    [string]$LlamaArchive,

    [string]$OutputDirectory = (Join-Path $PSScriptRoot 'dist')
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT -or -not [Environment]::Is64BitOperatingSystem) {
    throw 'Run this script in PowerShell on Windows x64.'
}

function Invoke-Checked {
    param([string]$Executable, [string[]]$CommandArguments)
    & $Executable @CommandArguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Executable exited with code $LASTEXITCODE."
    }
}

if ($PythonExe) {
    $PythonCommand = $PythonExe
    $PythonPrefix = @()
}
elseif (Get-Command py.exe -ErrorAction SilentlyContinue) {
    $PythonCommand = 'py.exe'
    $PythonPrefix = @('-3.12')
}
else {
    $PythonCommand = 'python.exe'
    $PythonPrefix = @()
}

$PythonCheck = "import struct, sys, tkinter; assert sys.platform == 'win32' and sys.version_info[:2] == (3, 12) and struct.calcsize('P') == 8, 'Install Python 3.12 x64'"
Invoke-Checked $PythonCommand ($PythonPrefix + @('-c', $PythonCheck))

$BuildDirectory = Join-Path $PSScriptRoot '.build'
$Venv = Join-Path $BuildDirectory "python-$Profile"
$BuildPython = Join-Path $Venv 'Scripts\python.exe'
if (-not (Test-Path -LiteralPath $BuildPython -PathType Leaf)) {
    Invoke-Checked $PythonCommand ($PythonPrefix + @('-m', 'venv', $Venv))
}

if ($Profile -eq '2' -and -not $TesseractDir) {
    $TesseractOnPath = Get-Command tesseract.exe -CommandType Application -ErrorAction SilentlyContinue
    if ($TesseractOnPath) {
        $TesseractDir = Split-Path -Parent ($TesseractOnPath | Select-Object -First 1).Source
    }
    else {
        $TesseractDir = Join-Path $env:ProgramFiles 'Tesseract-OCR'
    }
}
if ($Profile -eq '2' -and -not (Test-Path -LiteralPath (Join-Path $TesseractDir 'tesseract.exe') -PathType Leaf)) {
    throw 'Profile 2 requires a Windows x64 Tesseract 5 installation. Specify -TesseractDir.'
}

$RuntimeRequirements = if ($Profile -eq '2') { 'requirements-lite.txt' } else { 'requirements-standard.txt' }
$PipArgs = @(
    '-m', 'pip', 'install', '--disable-pip-version-check',
    '-r', (Join-Path $PSScriptRoot $RuntimeRequirements),
    '-r', (Join-Path $PSScriptRoot 'requirements-build.txt')
)
if ($Wheelhouse) {
    if (-not $Assets) {
        throw 'An offline build requires both -Wheelhouse and -Assets.'
    }
    $PipArgs += @('--no-index', '--find-links', (Resolve-Path -LiteralPath $Wheelhouse).Path)
}
Invoke-Checked $BuildPython $PipArgs
Invoke-Checked $BuildPython @('-m', 'pip', 'check')

if (-not $Assets) {
    $Assets = Join-Path $BuildDirectory 'downloaded-models'
    Invoke-Checked $BuildPython @((Join-Path $PSScriptRoot 'prepare_assets.py'), '--assets', $Assets, '--profile', $Profile)
}
$BuildArgs = @(
    (Join-Path $PSScriptRoot 'build_windows.py'),
    '--profile', $Profile,
    '--assets', (Resolve-Path -LiteralPath $Assets).Path,
    '--output-directory', $OutputDirectory
)
if ($Profile -eq '2') {
    $BuildArgs += @('--tesseract-dir', (Resolve-Path -LiteralPath $TesseractDir).Path)
}
if ($LlamaArchive) {
    $BuildArgs += @('--llama-archive', (Resolve-Path -LiteralPath $LlamaArchive).Path)
}
Invoke-Checked $BuildPython $BuildArgs
