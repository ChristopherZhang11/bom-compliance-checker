FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    BOMCHECK_HOST=0.0.0.0 \
    BOMCHECK_PORT=8765

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY run_server.py .
COPY app ./app

RUN mkdir -p /app/data

EXPOSE 8765

CMD ["python", "run_server.py"]
