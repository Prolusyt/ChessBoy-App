@echo off
rem First run creates a private Python environment, later runs just start ChessBoy.
cd /d "%~dp0"
if not exist .venv\Scripts\pythonw.exe (
    echo Setting up ChessBoy for the first time...
    py -3 -m venv .venv || python -m venv .venv || (echo Install Python 3.10+ from python.org first. & pause & exit /b 1)
    .venv\Scripts\python -m pip install --upgrade pip
    .venv\Scripts\python -m pip install -r requirements.txt || (pause & exit /b 1)
)
start "" .venv\Scripts\pythonw.exe -m chessboy
