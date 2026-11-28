@echo off
REM PartsMaker 3D - prepara o ambiente (só instala o que faltar) e abre o programa.
cd /d "%~dp0"
if not exist .venv (
    echo Criando ambiente Python...
    py -3.11 -m venv .venv || python -m venv .venv
    call .venv\Scripts\activate.bat
    python -m pip install --upgrade pip
) else (
    call .venv\Scripts\activate.bat
)
echo Verificando dependencias...
pip install -q -r requirements.txt
python main.py %*
