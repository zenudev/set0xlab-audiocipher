@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [1/3] Installing dependencies (sounddevice, numpy, pyinstaller)...
py -3 -m pip install --upgrade pip pyinstaller numpy sounddevice || python -m pip install --upgrade pip pyinstaller numpy sounddevice
echo [2/3] Building Set0xLAB-AudioCipher.exe ...
py -3 -m PyInstaller --noconfirm --onefile --windowed --icon assets\audiocipher.ico --name Set0xLAB-AudioCipher audiocipher.py || python -m PyInstaller --noconfirm --onefile --windowed --icon assets\audiocipher.ico --name Set0xLAB-AudioCipher audiocipher.py
echo [3/3] Done! File saved at: dist\Set0xLAB-AudioCipher.exe
explorer dist
pause
