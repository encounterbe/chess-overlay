@echo off
rem ==========================================================
rem  Chess Overlay - builds dist\ChessOverlay.exe (portable)
rem  Requires Python 3.9+ (python on PATH)
rem  For the installer use build_installer.ps1 instead.
rem ==========================================================
setlocal
cd /d "%~dp0"

echo.
echo [1/3] Checking Python ...
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python was not found. Install it from https://www.python.org
    echo        and tick "Add python.exe to PATH" during setup.
    goto :failed
)
python --version

echo.
echo [2/3] Installing packages ...
python -m pip install --upgrade -r requirements.txt
if errorlevel 1 goto :failed

echo.
echo [3/3] Building the exe ...
python -m PyInstaller --noconfirm ChessOverlay.spec
if errorlevel 1 goto :failed

echo.
echo ==========================================================
echo  Done: %~dp0dist\ChessOverlay.exe
if exist "dist\stockfish\stockfish*.exe" (
    echo  Stockfish found: dist\stockfish
) else (
    echo  Note: Stockfish is still missing. Put stockfish.exe from
    echo  https://stockfishchess.org/download/ into dist\stockfish\
)
echo ==========================================================
pause
exit /b 0

:failed
echo.
echo Build failed - see the messages above.
pause
exit /b 1
