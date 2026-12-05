FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PORT=10000
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home --uid 10001 appuser
COPY cloud/fea.py cloud/server.py ./cloud/
USER appuser
EXPOSE 10000
CMD ["sh", "-c", "exec uvicorn cloud.server:app --host 0.0.0.0 --port ${PORT} --workers 1 --limit-concurrency 8 --timeout-keep-alive 5 --no-access-log"]
