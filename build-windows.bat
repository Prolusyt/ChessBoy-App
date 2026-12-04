@echo off
rem Builds dist\ChessBoy\ChessBoy.exe (needs the dev requirements installed).
cd /d "%~dp0"
python -m PyInstaller --noconfirm --windowed --name ChessBoy ^
    --add-data "chessboy\templates.npz;chessboy" --add-data "chessboy\openings.tsv.gz;chessboy" ^
    --add-data "assets\pieces\cburnett;assets\pieces\cburnett" run_chessboy.py
