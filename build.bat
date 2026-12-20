@echo off
REM Voxora Studio build - produce the .exe + setup file
REM Output: dist\VoxoraStudio-X.Y.Z\VoxoraStudio.exe  (fixed EXE name)
REM        release\VoxoraStudio-X.Y.Z.exe
REM
REM Why the EXE name carries no version: setup writes to a fixed folder ({autopf}\VoxoraStudio),
REM shortcuts point at VoxoraStudio.exe.'yi gosterir. Surumlu EXE adi her surumde
REM A versioned EXE name would break shortcuts and the update path on every release.

cd /d "%~dp0"
set "PROJECT_ROOT=%CD%"
set "PYTHONPATH=%PROJECT_ROOT%"

if defined VOXORA_BUILD_PYTHON (
    set "PYEXE=%VOXORA_BUILD_PYTHON%"
) else (
    set "PYEXE=.venv\Scripts\python.exe"
)
for /f "tokens=2 delims== " %%V in ('findstr /b "__version__" app\version.py') do set "APP_VERSION=%%~V"
set "PACKAGE_STEM=VoxoraStudio-%APP_VERSION%"
set "APP_EXE=VoxoraStudio.exe"
REM Foreign DLLs from an agent/tool PATH must not leak into the package (can break Qt startup).
set "PATH=%SystemRoot%\System32;%SystemRoot%;%SystemRoot%\System32\Wbem;%SystemRoot%\System32\WindowsPowerShell\v1.0;%CD%\.venv\Scripts"
set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"

if not exist "%PYEXE%" (
    echo [ERROR] Virtualenv not found. Run setup.bat first.
    if not defined VOXORA_NONINTERACTIVE pause
    exit /b 1
)

echo ============================================================
echo Voxora Studio .exe + setup build  (v%APP_VERSION%)
echo ============================================================
echo.

REM Bundled ffmpeg/ffprobe pin (Gyan essentials pair; snapshot pair is not packaged).
set "EXPECTED_FFMPEG_VERSION=9.1-essentials_build-www.gyan.dev"
set "EXPECTED_FFMPEG_SHA256=ED8F66CB877087A96F5BBB40A2944F0E764F2AD8870D5CB647360D912E62BC07"
set "EXPECTED_FFPROBE_SHA256=DF0199F606FAA88E9AD192732A7C3987ACFB647663534C297772E17730611A08"
if not exist "bin\ffmpeg.exe" goto ffmpeg_pin_fail
if not exist "bin\ffprobe.exe" goto ffmpeg_pin_fail
for /f "delims=" %%V in ('bin\ffmpeg.exe -version 2^>nul ^| findstr /b "ffmpeg version"') do set "FFMPEG_LINE=%%V"
echo %FFMPEG_LINE% | findstr /c:"%EXPECTED_FFMPEG_VERSION%" >nul || goto ffmpeg_pin_fail
for /f "tokens=1" %%H in ('certutil -hashfile "bin\ffmpeg.exe" SHA256 ^| findstr /v ":"') do set "ACTUAL_FFMPEG_SHA256=%%H"
if /i not "%ACTUAL_FFMPEG_SHA256%"=="%EXPECTED_FFMPEG_SHA256%" goto ffmpeg_pin_fail
for /f "tokens=1" %%H in ('certutil -hashfile "bin\ffprobe.exe" SHA256 ^| findstr /v ":"') do set "ACTUAL_FFPROBE_SHA256=%%H"
if /i not "%ACTUAL_FFPROBE_SHA256%"=="%EXPECTED_FFPROBE_SHA256%" goto ffmpeg_pin_fail
echo [OK] Bundled ffmpeg/ffprobe pin verified (%EXPECTED_FFMPEG_VERSION%)
goto ffmpeg_pin_ok
:ffmpeg_pin_fail
echo [ERROR] Bundled ffmpeg/ffprobe pin mismatch. Expected %EXPECTED_FFMPEG_VERSION% with pinned SHA256 values.
if not defined VOXORA_NONINTERACTIVE pause
exit /b 1
:ffmpeg_pin_ok

echo [1/7] Verifying required imports...
REM EMA-ONNX + CPU/CUDA STT build: torch/chatterbox/torchaudio NEVER ENTER the package.
REM Downloadable TTS engines (.vxp) bring their own libraries.
"%PYEXE%" -c "import PyQt6, sounddevice, soundfile, pydub, send2trash, numpy, onnxruntime, faster_whisper, sherpa_onnx, PyInstaller, normalizer_tr; print('[OK] All imports fine (no torch, EMA ONNX + STT)')"
if errorlevel 1 (
    echo [ERROR] Import check failed. Run setup.bat first.
    if not defined VOXORA_NONINTERACTIVE pause
    exit /b 1
)

echo.
echo [2/7] Starting the PyInstaller build...
echo NOTE: this takes ~10-20 minutes.
echo.

REM Language catalogue is a single static module now; no extra hidden imports needed.

"%PYEXE%" -m PyInstaller ^
    --noconfirm ^
    --clean ^
    --onedir ^
    --noconsole ^
    --name "VoxoraStudio" ^
    --icon "app\assets\voxora.ico" ^
    --distpath "dist" ^
    --workpath "build_temp\%PACKAGE_STEM%" ^
    --hidden-import "PyQt6.sip" ^
    --hidden-import "sounddevice" ^
    --hidden-import "soundfile" ^
    --hidden-import "pydub" ^
    --hidden-import "send2trash" ^
    --hidden-import "numpy" ^
    --hidden-import "onnxruntime" ^
    --collect-all "normalizer_tr" ^
    --collect-all "faster_whisper" ^
    --collect-all "ctranslate2" ^
    --collect-all "tokenizers" ^
    --collect-all "av" ^
    --collect-all "sherpa_onnx" ^
    --exclude-module "matplotlib" ^
    --exclude-module "pandas" ^
    --exclude-module "notebook" ^
    --exclude-module "IPython" ^
    --exclude-module "pip" ^
    --exclude-module "torch" ^
    --exclude-module "torchaudio" ^
    --exclude-module "chatterbox" ^
    --exclude-module "perth" ^
    --exclude-module "diffusers" ^
    --exclude-module "transformers" ^
    --exclude-module "librosa" ^
    --exclude-module "numba" ^
    --exclude-module "scipy" ^
    --exclude-module "sklearn" ^
    --exclude-module "ema_lightning" ^
    --copy-metadata "requests" ^
    --add-data "bin;bin" ^
    --add-data "app\assets;app\assets" ^
    --add-data "assets;assets" ^
    --add-data "models\ema-onnx;models\ema-onnx" ^
    "app.py"

if errorlevel 1 (
    echo [ERROR] Build failed. Check the error message above.
    if not defined VOXORA_NONINTERACTIVE pause
    exit /b 1
)

"%PYEXE%" scripts\verify_build_sources.py "build_temp\%PACKAGE_STEM%\VoxoraStudio\COLLECT-00.toc"
if errorlevel 1 exit /b 1

if not exist "dist\VoxoraStudio\%APP_EXE%" (
    echo [ERROR] Expected EXE missing: dist\VoxoraStudio\%APP_EXE%
    if not defined VOXORA_NONINTERACTIVE pause
    exit /b 1
)

echo.
echo [3/7] Versioning the package folder...
REM `move /y` can report "Access denied" on a folder target (Defender scan);
REM Python shutil.move does the same job reliably.
REM NOTE: when the target folder exists, shutil.move opens it INSIDE
REM (dist\X\VoxoraStudio\...). So the target is deleted FIRST, then moved.
"%PYEXE%" -c "import shutil;from pathlib import Path;src=Path(r'dist\VoxoraStudio');dst=Path(r'dist\%PACKAGE_STEM%');shutil.rmtree(dst, ignore_errors=True);assert not dst.exists(), 'target not deleted: '+str(dst);shutil.move(str(src), str(dst));print('package:', dst)" 
if errorlevel 1 (
    echo [ERROR] dist\VoxoraStudio -^> dist\%PACKAGE_STEM% move failed.
    if not defined VOXORA_NONINTERACTIVE pause
    exit /b 1
)

REM No user data leaks into the package (state/logs/outputs no longer live in the program folder).
if exist "dist\%PACKAGE_STEM%\_internal\state" rmdir /s /q "dist\%PACKAGE_STEM%\_internal\state"
if exist "dist\%PACKAGE_STEM%\_internal\logs" rmdir /s /q "dist\%PACKAGE_STEM%\_internal\logs"
if exist "dist\%PACKAGE_STEM%\_internal\outputs" rmdir /s /q "dist\%PACKAGE_STEM%\_internal\outputs"

echo.
echo [4/7] Compiling the setup file (Inno Setup)...
if not exist "%ISCC%" (
    echo [ERROR] Inno Setup not found. Install: winget install JRSoftware.InnoSetup
    if not defined VOXORA_NONINTERACTIVE pause
    exit /b 1
)
if not exist "release" mkdir "release"
"%ISCC%" /Qp "installer\VoxoraStudio.iss" /DAppVersion=%APP_VERSION% /DSourceDir="%CD%\dist\%PACKAGE_STEM%"
if errorlevel 1 (
    echo [ERROR] Setup file failed to compile.
    if not defined VOXORA_NONINTERACTIVE pause
    exit /b 1
)

echo.
echo [5/7] Building portable ZIP package...
"%PYEXE%" scripts\make_portable_zip.py --version "%APP_VERSION%" --source "dist\%PACKAGE_STEM%" --output "release\VoxoraStudio-%APP_VERSION%-portable.zip"
if errorlevel 1 (
    echo [ERROR] Portable ZIP build failed.
    if not defined VOXORA_NONINTERACTIVE pause
    exit /b 1
)

echo.
echo [6/7] Checksum and size...
"%PYEXE%" -c "import hashlib,pathlib; p=pathlib.Path(r'release\VoxoraStudio-%APP_VERSION%.exe'); h=hashlib.sha256(p.read_bytes()).hexdigest(); s=p.with_name(p.name+'.sha256'); s.write_text(f'{h}  {p.name}\n', encoding='utf-8'); print(f'{p}  {p.stat().st_size/1048576:.1f} MB'); print('SHA256', h)"

echo.
echo [7/7] Delta update package (diff against the previous version, if any)...
"%PYEXE%" scripts\make_delta_candidates.py "%APP_VERSION%"

echo.
echo ============================================================
echo Build done.
echo   Package folder : dist\%PACKAGE_STEM%\%APP_EXE%
echo   Setup file     : release\VoxoraStudio-%APP_VERSION%.exe
echo   Portable ZIP   : release\VoxoraStudio-%APP_VERSION%-portable.zip
echo ============================================================
echo.
echo Install: double-click the setup file. Program Files'a kurulur,
echo settings and outputs stay under %%LOCALAPPDATA%%\VoxoraStudio.
echo Portable: extract the portable ZIP anywhere; data stays in .\data\.
echo.
if not defined VOXORA_NONINTERACTIVE pause
