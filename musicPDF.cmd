@echo off
rem Open musicPDF (the same as the Desktop shortcut setup.bat makes).
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0musicpdf.py" --app
