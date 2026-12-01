#requires -Version 7.4
[CmdletBinding()]
param([string]$Compiler, [switch]$Bootstrap)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$root = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $root
try {
    $local = Join-Path $root 'build\inno-7.1.1'
    if (-not $Compiler -and $Bootstrap -and -not (Test-Path -LiteralPath "$local\ISCC.exe")) {
        $downloads = New-Item -ItemType Directory -Force -Path 'build\downloads'
        $exe = Join-Path $downloads.FullName 'innosetup-7.1.1-x64.exe'
        if (-not (Test-Path -LiteralPath $exe)) {
            Invoke-WebRequest "https://github.com/jrsoftware/issrc/releases/download/is-7_1_1/innosetup-7.1.1-x64.exe" -OutFile $exe -MaximumRetryCount 2
        }
        if ((Get-FileHash -LiteralPath $exe).Hash -ne '8a5a6711c3766a6e5fb74f280ba0e3551e719ce94538d901fdbd1f8f9920b3f0') {
            throw 'Inno Setup checksum mismatch'
        }
        $proc = Start-Process -FilePath $exe -WindowStyle Hidden -Wait -PassThru -ArgumentList @(
            '/PORTABLE=1','/CURRENTUSER','/VERYSILENT','/NOICONS','/NORESTART','/SUPPRESSMSGBOXES',('/DIR="'+$local+'"'))
        if ($proc.ExitCode) { throw "Inno Setup bootstrap failed: $($proc.ExitCode)" }
    }
    if (-not $Compiler) {
        $Compiler = if (Test-Path -LiteralPath "$local\ISCC.exe") { "$local\ISCC.exe" } else { (Get-Command ISCC.exe).Source }
    }
    $version = (Get-Content -LiteralPath 'dist\LoopKite\version.txt' -Raw).Trim()
    if ($version -notmatch '^\d+\.\d+\.\d+$') { throw 'Expected stable X.Y.Z version' }
    $zip = Join-Path $root "dist\LoopKite-v$version-Portable-x64.zip"
    if ((Get-FileHash -LiteralPath $zip).Hash -ne (Get-Content -LiteralPath "$zip.sha256" -Raw).Split(' ')[0]) { throw 'Portable SHA-256 mismatch' }
    # Never build from the user's live folder. Only the verified ZIP is an installer input.
    $work = New-Item -ItemType Directory -Path (Join-Path 'build' ([IO.Path]::GetRandomFileName()))
    [IO.Compression.ZipFile]::ExtractToDirectory($zip, $work.FullName)
    $payload = Join-Path $work.FullName 'LoopKite'
    if ((Get-Content -LiteralPath "$payload\version.txt" -Raw) -cne $version) { throw 'Installer payload version mismatch' }
    & $Compiler '/Qp' "/DAppVersion=$version" "/DPayload=$payload" "/O$root\dist" 'installer\LoopKite.iss'
    Get-Item -LiteralPath "dist\LoopKite-v$version-Setup-x64.exe" | Select-Object Name,Length
} finally {
    if ($work -and $work.Parent.FullName -eq (Join-Path $root 'build') -and -not $work.LinkType) {
        Remove-Item -LiteralPath $work.FullName -Recurse -Force
    }
    Pop-Location
}
