FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev postgresql-client gcc antiword catdoc tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt

COPY . .

RUN mkdir -p /app/uploads /app/instance /app/backups /app/backups/database \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin studypulse \
    && chown -R studypulse:studypulse /app

USER studypulse
EXPOSE 5000

CMD ["sh", "-c", "python startup.py && exec gunicorn --workers 3 --threads 2 --timeout 60 --graceful-timeout 30 --bind 0.0.0.0:5000 run:app"]
