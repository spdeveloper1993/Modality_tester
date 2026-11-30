@echo off
REM Builds the portable single-file exe: dist\ModalityTester.exe
REM --uac-admin: the exe asks for Administrator rights at start (needed by the
REM built-in Windows packet capture used for passive port mirroring).
cd /d "%~dp0"
python -m pip install --upgrade pydicom pynetdicom pyinstaller || goto :err
python -m PyInstaller --noconfirm --clean --onefile --windowed --uac-admin ^
  --name ModalityTester ^
  --collect-submodules pynetdicom ^
  --collect-data pynetdicom ^
  --collect-submodules pydicom ^
  --exclude-module scapy --exclude-module matplotlib --exclude-module numpy ^
  --exclude-module PIL ^
  main.py || goto :err
echo.
echo Portable exe: %~dp0dist\ModalityTester.exe
exit /b 0
:err
echo BUILD FAILED
exit /b 1
