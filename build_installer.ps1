<#
  Baut release\SchachOverlay-Setup-<version>.exe

    .\build_installer.ps1                       # Stockfish aus dist\stockfish oder stockfish\
    .\build_installer.ps1 -DownloadStockfish    # Stockfish von GitHub laden (z. B. in CI)
    .\build_installer.ps1 -SkipTests
#>
param(
    [switch]$DownloadStockfish,
    [switch]$SkipTests,
    [string]$StockfishUrl = "https://github.com/official-stockfish/Stockfish/releases/latest/download/stockfish-windows-x86-64-universal.zip"
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# Zwischendateien in einen kurzen Pfad (Windows-Limit von 260 Zeichen bei tiefen Ordnern)
$work = Join-Path $env:TEMP "so_build"
$version = (python -c "import version; print(version.APP_VERSION)").Trim()
Write-Host "== Schach-Overlay $version ==" -ForegroundColor Green

Write-Host "[1/5] Pakete" -ForegroundColor Cyan
python -m pip install --disable-pip-version-check -q -r requirements.txt
if ($LASTEXITCODE) { throw "pip fehlgeschlagen" }

if (-not $SkipTests) {
    Write-Host "[2/5] Tests" -ForegroundColor Cyan
    python test_vision.py
    if ($LASTEXITCODE) { throw "Tests fehlgeschlagen" }
}

Write-Host "[3/5] App bauen" -ForegroundColor Cyan
python -m PyInstaller --noconfirm --distpath release\app --workpath "$work\app" SchachOverlay.spec
if ($LASTEXITCODE) { throw "PyInstaller (App) fehlgeschlagen" }

Write-Host "[4/5] Payload zusammenstellen" -ForegroundColor Cyan
$stage = "build\payload"
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
New-Item -ItemType Directory -Force "$stage\stockfish" | Out-Null
Copy-Item release\app\SchachOverlay.exe $stage
Copy-Item README.md $stage
if (Test-Path LICENSE) { Copy-Item LICENSE $stage }

$sfDir = @("dist\stockfish", "stockfish") | Where-Object { Test-Path "$_\stockfish*.exe" } | Select-Object -First 1
if ($DownloadStockfish -or -not $sfDir) {
    Write-Host "    lade Stockfish: $StockfishUrl"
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

# schlanker Deinstaller (dasselbe Programm, aber ohne Payload)
python -m PyInstaller --noconfirm --onefile --windowed `
    --name Uninstall `
    --icon "$PSScriptRoot\icon.ico" `
    --add-data "$PSScriptRoot\icon.ico;." `
    --collect-data customtkinter `
    --paths "$PSScriptRoot" `
    --distpath "$work\uninst_dist" --workpath "$work\uninst" --specpath "$work" `
    "$PSScriptRoot\installer\setup_app.py"
if ($LASTEXITCODE) { throw "PyInstaller (Deinstaller) fehlgeschlagen" }
Copy-Item "$work\uninst_dist\Uninstall.exe" $stage

$payload = "build\payload.zip"
if (Test-Path $payload) { Remove-Item $payload }
python -c "import shutil; shutil.make_archive(r'build\payload', 'zip', r'build\payload')"
if ($LASTEXITCODE) { throw "Zip fehlgeschlagen" }

Write-Host "[5/5] Installer bauen" -ForegroundColor Cyan
python -m PyInstaller --noconfirm --onefile --windowed `
    --name "SchachOverlay-Setup-$version" `
    --icon "$PSScriptRoot\icon.ico" `
    --add-data "$PSScriptRoot\build\payload.zip;." `
    --add-data "$PSScriptRoot\icon.ico;." `
    --collect-data customtkinter `
    --paths "$PSScriptRoot" `
    --distpath release --workpath "$work\installer" --specpath "$work" `
    "$PSScriptRoot\installer\setup_app.py"
if ($LASTEXITCODE) { throw "PyInstaller (Installer) fehlgeschlagen" }

$out = Get-Item "release\SchachOverlay-Setup-$version.exe"
Write-Host ""
Write-Host ("Fertig: {0}  ({1:N0} MB)" -f $out.FullName, ($out.Length / 1MB)) -ForegroundColor Green
