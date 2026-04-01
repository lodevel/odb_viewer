@echo off
REM ============================================================
REM  Build ODB++ Component Viewer into a standalone executable
REM  Output: dist\odb_viewer\odb_viewer.exe
REM ============================================================
cd /d "%~dp0"

echo === ODB++ Viewer Build ===
echo.

REM 1. Create/update build venv
if not exist ".venv_build" (
    echo Creating build virtual environment...
    python -m venv .venv_build
    if errorlevel 1 (
        echo ERROR: Failed to create venv. Make sure Python 3.10+ is installed.
        pause
        exit /b 1
    )
)

echo Activating build environment...
call .venv_build\Scripts\activate.bat

echo Installing dependencies...
pip install --quiet --upgrade pip
pip install --quiet -r requirements.txt
pip install --quiet pyinstaller

echo.
echo === Running PyInstaller ===
echo.

REM 2. Run PyInstaller
pyinstaller ^
    --name odb_viewer ^
    --noconfirm ^
    --onedir ^
    --windowed ^
    --icon NONE ^
    --hidden-import odb_image_generator ^
    --hidden-import odb_image_generator.models ^
    --hidden-import odb_image_generator.parsing ^
    --hidden-import odb_image_generator.parsing.archive ^
    --hidden-import odb_image_generator.parsing.profile ^
    --hidden-import odb_image_generator.parsing.components ^
    --hidden-import odb_image_generator.parsing.features ^
    --hidden-import odb_image_generator.rendering ^
    --hidden-import odb_image_generator.rendering.layers ^
    --hidden-import odb_image_generator.export ^
    --hidden-import odb_image_generator.parallel ^
    --paths src ^
    --paths "src\odb_viewer\odb_image_generator" ^
    src\entry_point.py

if errorlevel 1 (
    echo.
    echo ERROR: PyInstaller build failed.
    pause
    exit /b 1
)

echo.
echo === Build complete ===
echo Output: dist\odb_viewer\odb_viewer.exe
echo.
echo You can run it directly or copy the dist\odb_viewer folder anywhere.
pause
