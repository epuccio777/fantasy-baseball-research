FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN playwright install chromium --with-deps

COPY . .
RUN mkdir -p instance

CMD gunicorn --bind 0.0.0.0:${PORT:-8080} --timeout 300 --workers 1 app:app
