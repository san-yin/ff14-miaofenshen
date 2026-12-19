@echo off
cd /d "%~dp0"
if exist "%~dp0狒狒猫分身.exe" (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~dp0狒狒猫分身.exe' -WorkingDirectory '%~dp0' -Verb RunAs"
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath 'pythonw.exe' -ArgumentList '%~dp0ffxiv_keysync.py' -WorkingDirectory '%~dp0' -Verb RunAs"
)
