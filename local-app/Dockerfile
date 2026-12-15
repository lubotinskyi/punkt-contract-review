FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY web ./web
COPY examples ./examples
COPY run.py ./
ENV CONTRACT_DATA_DIR=/app/data BIND_HOST=0.0.0.0 PORT=8000
EXPOSE 8000
CMD ["python", "run.py"]
