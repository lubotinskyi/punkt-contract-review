FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --user-group --no-create-home --home-dir /app punkt \
    && install -d -o punkt -g punkt /app/data
COPY requirements-lock.txt .
RUN pip install --no-cache-dir -r requirements-lock.txt
COPY app ./app
COPY web ./web
COPY ["examples/manifest.json", "examples/Договор.txt", "examples/Типовая форма.txt", "examples/Положение.txt", "examples/Спецификация.txt", "examples/Поставщики.csv", "./examples/"]
COPY run.py release.py ./
USER punkt
ENV CONTRACT_DATA_DIR=/app/data BIND_HOST=0.0.0.0 PORT=8000
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=4s --start-period=25s --retries=5 CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/api/bootstrap',timeout=3).close()"]
CMD ["python", "run.py"]
