@echo off
REM Builds dist\Maj-Management-CMMS-Alpha-1.03.exe on a Windows computer with Python 3.10+ installed.
REM Run this from the mmb-maint folder: windows\build_windows.bat
setlocal
cd /d "%~dp0\.."

py -m venv .venv || goto :error
call .venv\Scripts\activate.bat || goto :error
python -m pip install --upgrade pip || goto :error
python -m pip install -r requirements.txt pyinstaller || goto :error

python -m PyInstaller --noconfirm --onefile --console --name Maj-Management-CMMS-Alpha-1.03 ^
  --collect-data tzdata ^
  --add-data "app\templates;app\templates" ^
  --add-data "app\static;app\static" ^
  --add-data "app\import_templates;app\import_templates" ^
  windows\launcher.py || goto :error

echo.
echo Built: %CD%\dist\Maj-Management-CMMS-Alpha-1.03.exe
echo Copy that single file anywhere on this laptop and double-click it.
goto :eof

:error
echo.
echo Build failed. Scroll up for the first error.
exit /b 1
