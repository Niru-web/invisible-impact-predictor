@echo off
echo.
echo  ============================================
echo   Invisible Impact Predictor - Starting...
echo  ============================================
echo.
cd backend
pip install -r requirements.txt --quiet
echo  On this PC:   http://localhost:8000
echo  On a phone (same Wi-Fi): open the app, then Profile tab - "Open on your phone" shows a QR code.
echo  If Windows Firewall asks, allow Python on Private networks.
echo  Press Ctrl+C to stop.
echo.
start "" http://localhost:8000
python -m uvicorn main:app --host 0.0.0.0 --port 8000
