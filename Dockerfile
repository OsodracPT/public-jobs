FROM python:3.12-slim

WORKDIR /app

# Install lxml build dependencies
RUN apt-get update && \
    apt-get install -y --no-install-recommends libxml2 libxslt1.1 && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# SQLite database is stored in a volume
VOLUME ["/app/data"]
ENV DB_PATH=/app/data/jobs.db

EXPOSE 8000

CMD ["python", "app.py"]
