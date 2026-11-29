@echo off
cd /d "%~dp0"
echo Installing requirements...
py -m pip install -r requirements.txt pyinstaller || goto :err
echo Building PhoneLink.exe...
py -m PyInstaller --noconfirm PhoneLink.spec || goto :err
echo.
echo Done: dist\PhoneLink.exe
pause
exit /b 0
:err
echo Build failed. Make sure Python 3.12 or newer is installed with "Add to PATH" ticked.
pause
exit /b 1
