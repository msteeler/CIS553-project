FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    RFQ_APP_DATA=/app/data/app

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY rfq ./rfq
COPY web ./web
COPY prompts ./prompts
COPY schemas ./schemas
COPY ShipQuote ./ShipQuote
COPY data/pricing ./data/pricing
COPY extract_rfq.py .

RUN useradd --create-home --uid 10001 app \
    && mkdir -p /app/data/app /app/data/pricing/live /app/data/extraction \
    && chown -R app:app /app/data
USER app

EXPOSE 8000
HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/login.html', timeout=2).close()"

CMD ["python", "-m", "uvicorn", "web.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
