@echo off
REM Voxora Studio launcher
REM Eksik paket varsa veya NVIDIA PC'de CUDA aktif degilse kurulumu otomatik tamamlar.
REM Cift tiklandiginda kalici bir terminal penceresi gostermeden calistir.
REM Hata ayiklamak icin: set VOXORA_SHOW_CONSOLE=1 && run.bat
REM TXTOTTS_* degiskenleri eski kurulumlarla uyumluluk icin kabul edilir.
if not defined VOXORA_SHOW_CONSOLE if defined TXTOTTS_SHOW_CONSOLE set "VOXORA_SHOW_CONSOLE=%TXTOTTS_SHOW_CONSOLE%"
if not defined VOXORA_HIDDEN if defined TXTOTTS_HIDDEN set "VOXORA_HIDDEN=%TXTOTTS_HIDDEN%"
if not defined VOXORA_HIDDEN if not defined VOXORA_SHOW_CONSOLE (
    start "" wscript.exe "%~dp0run_hidden.vbs"
    exit /b
)

cd /d "%~dp0"
set "PROJECT_ROOT=%CD%"
set "PYTHONPATH=%PROJECT_ROOT%"

set "VENV=.venv"
set "PYEXE=%VENV%\Scripts\python.exe"

if not exist "%PYEXE%" (
    echo [BILGI] Sanal ortam bulunamadi. Kurulum baslatiliyor...
    call setup.bat
    if errorlevel 1 exit /b 1
)

REM Core runtime only (EMA ONNX). torch/torchaudio are optional-engine packages (.vxp),
REM so their absence must NOT re-run setup on every launch.
"%PYEXE%" -c "import numpy, onnxruntime, normalizer_tr, PyQt6, sounddevice, soundfile, pydub, send2trash" >nul 2>&1
if errorlevel 1 (
    echo [BILGI] Eksik paket bulundu. Kurulum/guncelleme baslatiliyor...
    call setup.bat
    if errorlevel 1 exit /b 1
)

REM CUDA check only when torch is actually installed in this venv (optional engines).
"%PYEXE%" -c "import torch" >nul 2>&1
if errorlevel 1 goto :launch
nvidia-smi -L >nul 2>&1
if not errorlevel 1 (
    "%PYEXE%" -c "import torch, sys; cuda=torch.cuda.is_available(); gpu=torch.cuda.get_device_name(0) if cuda else '?'; print(f'cuda={cuda} gpu={gpu}'); sys.exit(0 if cuda else 1)"
    if errorlevel 1 (
        echo [UYARI] NVIDIA GPU bulundu ama PyTorch CUDA aktif degil. GPU kurulumu deneniyor...
        call setup.bat
        if errorlevel 1 exit /b 1
    ) else (
        echo [OK] PyTorch CUDA aktif
    )
)

:launch
"%PYEXE%" app.py
if errorlevel 1 (
    echo.
    echo [HATA] Program beklenmeyen bir hata ile kapandi.
    pause
)
