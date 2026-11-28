#!/bin/sh
cd "$(dirname "$0")/backend"
pip install -r requirements.txt --quiet
echo "On this PC: http://localhost:8000  ·  On a phone (same Wi-Fi): Profile tab → Open on your phone"
python -m uvicorn main:app --host 0.0.0.0 --port 8000
