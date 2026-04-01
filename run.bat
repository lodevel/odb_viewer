@echo off
REM --- ODB++ Component Viewer ---
REM Usage:  run.bat                    (opens with empty window)
REM         run.bat path\to\board.tgz  (opens and loads the archive)
REM -------------------------------------------------
cd /d "%~dp0"

set "PYTHONPATH=%~dp0src"
python -m odb_viewer %*