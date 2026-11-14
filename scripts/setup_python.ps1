#requires -Version 7.4
<#
.SYNOPSIS
Prepare the checkout's portable CPython, or a fresh interpreter for build_windows.ps1.
#>
[CmdletBinding()]
param([string]$BuildDirectory)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
if (-not $IsWindows -or [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'X64') {
    throw 'The portable Python distribution requires Windows x64.'
}
$root = Split-Path -Parent $PSScriptRoot
$release = '20261215'
$asset = "cpython-3.13.18+$release-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
$sha256 = '8eeb270d51cc9cd544cb6c314719f170b251859b61016ec7915494d016ef5932'
$baseUrl = "https://github.com/astral-sh/python-build-standalone/releases/download/$release"

Push-Location -LiteralPath $root
try {
    $target = $root
    $requirements = 'requirements-dev.txt'
    if ($BuildDirectory) {
        $work = Get-Item -LiteralPath $BuildDirectory
        if ($work.Parent.FullName -ne (Join-Path $root 'build') -or $work.LinkType) {
            throw 'Expected a fresh build directory under build/.'
        }
        $target = $work.FullName
        $requirements = 'requirements-build.txt'
    }
    $homeDir = Join-Path $target 'python'
    $python = Join-Path $homeDir 'python.exe'
    $marker = Join-Path $homeDir '.loopkite-python'
    if (Test-Path -LiteralPath $homeDir) {
        # Never install into an unrelated or redirected interpreter.
        if ($BuildDirectory -or (Get-Item -LiteralPath $homeDir).LinkType -or
            -not (Test-Path -LiteralPath $marker) -or (Get-Content -LiteralPath $marker -Raw).Trim() -ne $sha256) {
            throw "Unrecognized Python directory: $homeDir. Move it aside before running setup."
        }
    } else {
        $cache = New-Item -ItemType Directory -Force -Path 'build\downloads'
        $archive = Join-Path $cache.FullName $asset
        if (-not (Test-Path -LiteralPath $archive)) {
            Write-Host "Downloading $asset"
            $url = "$baseUrl/$([uri]::EscapeDataString($asset))"
            Invoke-WebRequest $url -OutFile "$archive.part" -MaximumRetryCount 2
            if ((Get-FileHash -LiteralPath "$archive.part").Hash -ne $sha256) {
                throw 'CPython download checksum mismatch'
            }
            Rename-Item -LiteralPath "$archive.part" -NewName $asset
        }
        if ((Get-FileHash -LiteralPath $archive).Hash -ne $sha256) {
            throw "Invalid cached CPython: $archive"
        }
        New-Item -ItemType Directory -Path $homeDir | Out-Null
        tar.exe -xf $archive --strip-components 1 -C $homeDir
        # Restrict imports to this distribution; site processes the editable packages' .pth files.
        Set-Content -LiteralPath "$homeDir\python313._pth" -Encoding ascii -Value @(
            '.', 'DLLs', 'Lib', 'Lib\site-packages', 'import site'
        )
        Set-Content -LiteralPath $marker -Value $sha256 -Encoding ascii
    }
    & $python -I -c 'import sys, pathlib; assert pathlib.Path(sys.base_prefix).samefile(sys.argv[1]) and sys.prefix == sys.base_prefix; print(sys.executable, sys.version.split()[0])' $homeDir
    $pip = @('-I', '-X', 'utf8', '-m', 'pip', '--isolated', '--disable-pip-version-check', '--no-input')
    & $python @pip install --no-warn-script-location --require-hashes --only-binary :all: -r $requirements

    $packages = (Get-ChildItem -Path 'packages\loopkite-*' -Directory | Sort-Object Name).FullName
    if ($BuildDirectory) {
        # Package the installed wheels, not editable paths from the development environment.
        $wheels = Join-Path $target 'wheels'
        & $python @pip wheel --no-build-isolation --no-index --no-deps --wheel-dir $wheels @packages
        & $python -I scripts\verify_wheels.py $wheels
        $files = (Get-ChildItem -LiteralPath $wheels -Filter '*.whl').FullName
        & $python @pip install --no-warn-script-location --no-index --no-deps @files
    } else {
        $editable = foreach ($package in $packages) { '-e'; $package }
        & $python @pip install --no-warn-script-location --no-build-isolation --no-index --no-deps @editable
    }
    & $python @pip check
} finally {
    Pop-Location
}
