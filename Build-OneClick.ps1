[CmdletBinding()]
param([switch]$NoOpen)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Push-Location -LiteralPath $PSScriptRoot
try {
    $output = Join-Path $PSScriptRoot ('dist\' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
    $config = @{}
    if (Test-Path -LiteralPath '.\Build.local.psd1' -PathType Leaf) {
        $config = Import-PowerShellDataFile -LiteralPath '.\Build.local.psd1'
    }
    $python = $config['BuildPython']
    $assets = $config['Assets']
    if ($assets -and -not (Test-Path -LiteralPath $assets -PathType Container)) {
        Write-Warning '找不到配置的模型目录，将按标准流程准备模型。'
        $assets = $null
    }
    if (-not $assets -and (Test-Path -LiteralPath '.\prepared-assets' -PathType Container)) {
        $assets = '.\prepared-assets'
    }

    Write-Host "正在构建 OCRTranslate 4GB，输出目录为 $output"
    if ($assets -and $python -and (Test-Path -LiteralPath $python -PathType Leaf)) {
        Write-Host '使用已准备好的 Python 环境和模型，跳过依赖安装和模型下载。'
        & $python -B -u .\build_windows.py --profile 4 --assets $assets --output-directory $output
        if ($LASTEXITCODE -ne 0) {
            throw "打包或自检失败，退出码为 $LASTEXITCODE。"
        }
    } else {
        $options = @{ Profile = '4'; OutputDirectory = $output }
        if ($assets) { $options.Assets = $assets }
        if ($assets -and (Test-Path -LiteralPath '.\wheelhouse' -PathType Container)) {
            $options.Wheelhouse = '.\wheelhouse'
        }
        if ($config['PythonExe']) { $options.PythonExe = $config['PythonExe'] }
        Write-Host '正在准备 Python 3.12 构建环境。首次构建可能需要联网。'
        & .\Build-Windows.ps1 @options
    }

    Write-Host "打包和自检通过。分发文件为 $output\OCRTranslate-4GB.zip" -ForegroundColor Green
    if (-not $NoOpen) { Invoke-Item -LiteralPath $output }
} finally {
    Pop-Location
}
