@echo off
REM PartsMaker 3D - instala as dependências na primeira vez e abre o programa.
cd /d "%~dp0"
if not exist .venv (
    echo Criando ambiente Python...
    py -3.11 -m venv .venv || python -m venv .venv
    call .venv\Scripts\activate.bat
    python -m pip install --upgrade pip
    pip install -r requirements.txt
) else (
    call .venv\Scripts\activate.bat
)
python main.py %*
