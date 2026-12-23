@echo off
rem Starts the Sentinel Vision web app and opens it in the browser when it is ready.
rem Keep this window open while using the app. Press Ctrl+C to stop it.
cd /d "%~dp0wireframe-prototype"
start "" /b powershell -NoProfile -Command "for($i=0;$i -lt 180;$i++){try{$c=New-Object Net.Sockets.TcpClient('127.0.0.1',8765);$c.Close();Start-Process 'http://127.0.0.1:8765';break}catch{Start-Sleep 1}}"
"..\.venv\Scripts\python.exe" run_local.py
pause
