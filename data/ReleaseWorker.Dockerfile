FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir 'psycopg[binary]==3.3.10'
COPY data/release_worker.py data/release_digest.py data/snapshot_errors.py .
USER 65534
ENTRYPOINT ["python", "-u", "release_worker.py"]
