<#
  Builds release\ChessOverlay-Setup-<version>.exe

    .\build_installer.ps1                       # Stockfish from dist\stockfish or stockfish\
    .\build_installer.ps1 -DownloadStockfish    # download Stockfish from GitHub (e.g. in CI)
    .\build_installer.ps1 -SkipTests
#>
param(
    [switch]$DownloadStockfish,
    [switch]$SkipTests,
    [string]$StockfishUrl = "https://github.com/official-stockfish/Stockfish/releases/latest/download/stockfish-windows-x86-64-universal.zip"
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# intermediate files go to a short path (Windows 260-character limit in deep folders)
$work = Join-Path $env:TEMP "so_build"
$version = (python -c "import version; print(version.APP_VERSION)").Trim()
Write-Host "== Chess Overlay $version ==" -ForegroundColor Green

Write-Host "[1/5] Packages" -ForegroundColor Cyan
python -m pip install --disable-pip-version-check -q -r requirements.txt
if ($LASTEXITCODE) { throw "pip failed" }

if (-not $SkipTests) {
    Write-Host "[2/5] Tests" -ForegroundColor Cyan
    python test_vision.py
    if ($LASTEXITCODE) { throw "tests failed" }
}

Write-Host "[3/5] Building the app" -ForegroundColor Cyan
python -m PyInstaller --noconfirm --distpath release\app --workpath "$work\app" ChessOverlay.spec
if ($LASTEXITCODE) { throw "PyInstaller (app) failed" }

Write-Host "[4/5] Staging the payload" -ForegroundColor Cyan
$stage = "build\payload"
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
New-Item -ItemType Directory -Force "$stage\stockfish" | Out-Null
Copy-Item release\app\ChessOverlay.exe $stage
Copy-Item README.md $stage
if (Test-Path LICENSE) { Copy-Item LICENSE $stage }

$sfDir = @("dist\stockfish", "stockfish") | Where-Object { Test-Path "$_\stockfish*.exe" } | Select-Object -First 1
if ($DownloadStockfish -or -not $sfDir) {
    Write-Host "    downloading Stockfish: $StockfishUrl"
    $zip = "build\stockfish.zip"
    Invoke-WebRequest -Uri $StockfishUrl -OutFile $zip -UseBasicParsing
    $sfx = "build\stockfish_x"
    if (Test-Path $sfx) { Remove-Item -Recurse -Force $sfx }
    Expand-Archive $zip -DestinationPath $sfx
    $exe = Get-ChildItem $sfx -Recurse -Filter "stockfish*.exe" | Select-Object -First 1
    $lic = Get-ChildItem $sfx -Recurse -Include "Copying.txt", "COPYING*" | Select-Object -First 1
    Copy-Item $exe.FullName "$stage\stockfish\"
    if ($lic) { Copy-Item $lic.FullName "$stage\stockfish\Copying.txt" }
} else {
    Copy-Item "$sfDir\*" "$stage\stockfish\"
}

# slim uninstaller (same program, but without the payload)
python -m PyInstaller --noconfirm --onefile --windowed `
    --name Uninstall `
    --icon "$PSScriptRoot\icon.ico" `
    --add-data "$PSScriptRoot\icon.ico;." `
    --collect-data customtkinter `
    --paths "$PSScriptRoot" `
    --distpath "$work\uninst_dist" --workpath "$work\uninst" --specpath "$work" `
    "$PSScriptRoot\installer\setup_app.py"
if ($LASTEXITCODE) { throw "PyInstaller (uninstaller) failed" }
Copy-Item "$work\uninst_dist\Uninstall.exe" $stage

$payload = "build\payload.zip"
if (Test-Path $payload) { Remove-Item $payload }
python -c "import shutil; shutil.make_archive(r'build\payload', 'zip', r'build\payload')"
if ($LASTEXITCODE) { throw "zip failed" }

Write-Host "[5/5] Building the installer" -ForegroundColor Cyan
python -m PyInstaller --noconfirm --onefile --windowed `
    --name "ChessOverlay-Setup-$version" `
    --icon "$PSScriptRoot\icon.ico" `
    --add-data "$PSScriptRoot\build\payload.zip;." `
    --add-data "$PSScriptRoot\icon.ico;." `
    --collect-data customtkinter `
    --paths "$PSScriptRoot" `
    --distpath release --workpath "$work\installer" --specpath "$work" `
    "$PSScriptRoot\installer\setup_app.py"
if ($LASTEXITCODE) { throw "PyInstaller (installer) failed" }

$out = Get-Item "release\ChessOverlay-Setup-$version.exe"
Write-Host ""
Write-Host ("Done: {0}  ({1:N0} MB)" -f $out.FullName, ($out.Length / 1MB)) -ForegroundColor Green
