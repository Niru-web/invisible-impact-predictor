# Invisible Impact Predictor: one container serves the API and the web app.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 IIP_DB_PATH=/data/iip.db
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend backend
COPY frontend frontend
RUN rm -f backend/waqi_token.txt backend/aviationstack_key.txt backend/anthropic_key.txt && mkdir -p /data
WORKDIR /app/backend
EXPOSE 8000
# Hosting services set $PORT; locally it defaults to 8000.
CMD ["sh", "-c", "python -m uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
