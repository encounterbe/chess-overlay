@echo off
rem ==========================================================
rem  Schach-Overlay - baut dist\SchachOverlay.exe
rem  Voraussetzung: Python 3.9+ ist installiert (python im PATH)
rem ==========================================================
setlocal
cd /d "%~dp0"

echo.
echo [1/3] Python pruefen ...
python --version >nul 2>&1
if errorlevel 1 (
    echo FEHLER: Python wurde nicht gefunden. Bitte von https://www.python.org installieren
    echo         und beim Setup "Add python.exe to PATH" anhaken.
    goto :fehler
)
python --version

echo.
echo [2/3] Pakete installieren ...
python -m pip install --upgrade -r requirements.txt
if errorlevel 1 goto :fehler

echo.
echo [3/3] exe bauen ...
python -m PyInstaller --noconfirm --onefile --windowed ^
    --name SchachOverlay ^
    --icon icon.ico ^
    --add-data "icon.ico;." ^
    --collect-data customtkinter ^
    --exclude-module test_vision ^
    main.py
if errorlevel 1 goto :fehler

echo.
echo ==========================================================
echo  Fertig: %~dp0dist\SchachOverlay.exe
if exist "dist\stockfish\stockfish*.exe" (
    echo  Stockfish gefunden: dist\stockfish
) else (
    echo  Hinweis: Stockfish fehlt noch. stockfish.exe von
    echo  https://stockfishchess.org/download/ nach dist\stockfish\ legen.
)
echo ==========================================================
pause
exit /b 0

:fehler
echo.
echo Build fehlgeschlagen - siehe Meldungen oben.
pause
exit /b 1
