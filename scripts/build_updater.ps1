#requires -Version 7.4
[CmdletBinding()]
param(
    [ValidateSet('Debug','Release')][string]$Configuration = 'Release',
    [ValidatePattern('^[0-9]+\.[0-9]+$')][string]$VCToolsVersion
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$root = Split-Path -Parent $PSScriptRoot
$build = Join-Path $root "build\updater-$Configuration"
# Keep only the first PATH match; interpolating multiple hits would join paths with spaces.
$compiler = (Get-Command clang-cl.exe -CommandType Application -TotalCount 1).Source
$llvm = Split-Path $compiler -Parent
$ninja = (Get-Command ninja.exe -CommandType Application -TotalCount 1).Source
Write-Host "Clang: $compiler; Ninja: $ninja"
$cache = New-Item -ItemType Directory -Force -Path "$root\build\downloads"
$zip = Join-Path $cache.FullName 'miniz-3.1.2.zip'
if (-not (Test-Path -LiteralPath $zip)) {
    Invoke-WebRequest 'https://github.com/richgel999/miniz/releases/download/3.1.2/miniz-3.1.2.zip' -OutFile $zip -MaximumRetryCount 2
}
if ((Get-FileHash -LiteralPath $zip).Hash -ne 'f0446d863f9c19926ad9483c523fdc42e42b8d4a6a431d27e09d49c79a140d9a') {
    throw 'miniz checksum mismatch'
}
$deps = Join-Path $root 'build\deps\miniz-3.1.2'
Expand-Archive -LiteralPath $zip -DestinationPath $deps -Force
# The VS developer shell supplies only the Windows SDK and C/C++ headers and libraries.
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw 'Windows SDK and Visual Studio C++ build tools are required.' }
Import-Module "$vs\Common7\Tools\Microsoft.VisualStudio.DevShell.dll"
$devArgs = '-arch=x64 -host_arch=x64 -no_logo'
if ($VCToolsVersion) { $devArgs += " -vcvars_ver=$VCToolsVersion" }
Enter-VsDevShell -VsInstallPath $vs -SkipAutomaticLocation -DevCmdArguments $devArgs
if ($VCToolsVersion -and $env:VCToolsVersion -notlike "$VCToolsVersion.*") {
    throw "Requested MSVC headers and libraries $VCToolsVersion, but DevShell selected '$env:VCToolsVersion'."
}
Write-Host "MSVC headers and libraries: $env:VCToolsInstallDir"
& cmake -S "$root\native\updater" -B $build -G Ninja "-DCMAKE_BUILD_TYPE=$Configuration" `
    "-DCMAKE_MAKE_PROGRAM=$ninja" "-DCMAKE_C_COMPILER=$compiler" "-DCMAKE_CXX_COMPILER=$compiler" `
    "-DCMAKE_LINKER=$llvm\lld-link.exe" "-DCMAKE_AR=$llvm\llvm-lib.exe" "-DMINIZ_DIR=$($deps.Replace('\','/'))"
& cmake --build $build --parallel
& ctest --test-dir $build --output-on-failure
if (Test-Path -LiteralPath "$root\dist\LoopKite\version.txt") {
    $v = (Get-Content -LiteralPath "$root\dist\LoopKite\version.txt" -Raw).Trim()
    if ($v -notmatch '^\d+\.\d+\.\d+$') { throw 'Unexpected payload version' }
    Push-Location -LiteralPath $build
    try { & "$build\updater_tests.exe" "$root\dist\LoopKite-v$v-Portable-x64.zip" $v }
    finally { Pop-Location }
}
if ($Configuration -eq 'Release') {
    $dist = New-Item -ItemType Directory -Force -Path "$root\dist"
    Copy-Item -LiteralPath "$build\updater-x64.exe" -Destination $dist.FullName -Force
    Get-FileHash -LiteralPath "$dist\updater-x64.exe"
}
