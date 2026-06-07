@echo off
cd /d "%~dp0"
echo Installing dependencies...
pip install -r requirements.txt -q
echo Starting Video2Chinese server...
echo Open http://127.0.0.1:5000 in your browser
python app.py
pause
