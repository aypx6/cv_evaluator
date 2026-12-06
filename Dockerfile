FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CV_EVALUATOR_DB_PATH=/app/data/cv_evaluator.db

WORKDIR /app

# Optional OCR support for scanned PDFs
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    poppler-utils \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt pytesseract pdf2image pillow

COPY app ./app
COPY config ./config
COPY data ./data
COPY static ./static
COPY README.md RUBRIC.md ./

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
