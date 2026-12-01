#requires -Version 7.4
<#
.SYNOPSIS
Build and smoke-test the portable Windows x64 distribution without a system Python or venv.
#>
[CmdletBinding()]
param([string]$Tag)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$root = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $root
$work = $null
try {
    $build = New-Item -ItemType Directory -Path 'build' -Force
    if ($build.LinkType) { throw 'Expected a local build directory.' }
    $work = New-Item -ItemType Directory -Path (Join-Path $build.FullName ([IO.Path]::GetRandomFileName()))
    & .\scripts\setup_python.ps1 -BuildDirectory $work.FullName
    $python = Join-Path $work.FullName 'python\python.exe'
    $version = & $python -I -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])'
    if ($Tag -and $Tag -cne "v$version") { throw "Expected tag v$version, got $Tag" }
    Write-Host "Building LoopKite $version with $python"
    & $python -I -X utf8 -m unittest discover -s tests

    $out = Join-Path $work.FullName 'out'
    & $python -I -m PyInstaller --log-level WARN --workpath (Join-Path $work.FullName 'pyi') `
        --distpath $out scripts\windows\loopkite.spec
    $bundle = Join-Path $out 'LoopKite'
    Copy-Item -LiteralPath 'README.md' -Destination $bundle
    New-Item -ItemType Directory -Path "$bundle\examples" | Out-Null
    Copy-Item -LiteralPath 'examples\public-notes.md' -Destination "$bundle\examples"
    Copy-Item -LiteralPath "$work\python\LICENSE.txt" -Destination "$bundle\LICENSE-Python.txt"
    Set-Content -LiteralPath "$bundle\version.txt" -Value $version -Encoding ascii -NoNewline
    Set-Content -LiteralPath "$bundle\runtime.lock" -Value 'LoopKite' -Encoding ascii -NoNewline
    Set-Content -LiteralPath "$bundle\portable.flag" -Value 'portable' -Encoding ascii -NoNewline
    $zip = Join-Path $out "LoopKite-v$version-Portable-x64.zip"
    [IO.Compression.ZipFile]::CreateFromDirectory($bundle, $zip, 'Optimal', $true)
    & $python -I -X utf8 scripts\verify_windows.py $zip $version

    # The archive is always made from the fresh staging tree, never from an old local dist/.
    $dist = New-Item -ItemType Directory -Force -Path 'dist'
    Copy-Item -LiteralPath $bundle -Destination $dist.FullName -Recurse -Force
    Copy-Item -LiteralPath $zip -Destination $dist.FullName -Force
    $name = Split-Path -Leaf $zip
    $hash = (Get-FileHash -LiteralPath $zip).Hash.ToLowerInvariant()
    Set-Content -LiteralPath "$dist\$name.sha256" -Value "$hash  $name" -Encoding ascii
    Write-Host "Verified $dist\$name ($hash)"
} finally {
    # Only this invocation's scratch directory is disposable; leave downloads and dist intact.
    if ($work -and $work.Parent.FullName -eq (Join-Path $root 'build') -and -not $work.LinkType) {
        Remove-Item -LiteralPath $work.FullName -Recurse -Force
    }
    Pop-Location
}
