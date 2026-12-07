@echo off
REM PartsMaker 3D - TESTE: gera um modelo 3D a partir de uma foto (TripoSG no Hugging Face).
REM Arraste a foto em cima deste arquivo, ou rode: gerar_3d_da_foto.bat foto.jpg
cd /d "%~dp0"
if "%~1"=="" (
    echo Arraste uma foto JPG/PNG em cima deste arquivo.
    pause
    exit /b 1
)
if not exist .venv (
    py -3.11 -m venv .venv || python -m venv .venv
)
call .venv\Scripts\activate.bat
echo Verificando dependencias...
pip install -q -r requirements-ia.txt
python tools\foto_para_3d.py %*
pause
