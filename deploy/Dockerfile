FROM python:3.12-slim
WORKDIR /app
COPY server/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir /data && chown 10001:10001 /data
COPY server /app/server
USER 10001:10001
ENV INK_DB=/data/ink.db PYTHONDONTWRITEBYTECODE=1
CMD ["uvicorn","server.app:app","--host","0.0.0.0","--port","8080","--no-access-log","--limit-concurrency","16"]
