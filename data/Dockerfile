FROM python:3.12-slim AS runtime
WORKDIR /app
COPY data/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY data/publish_snapshot.py data/quality.py data/ingest.py data/replay.py data/postgres_source.py data/ticket_source.py data/snapshot_errors.py .
COPY data/profiles.yml data/release_digest.py data/backfill.py data/intake.py .
COPY domains/retail/source.json ./projects/retail/source.json
COPY domains/retail/dbt ./projects/retail
COPY domains/techops/dbt ./projects/techops
ENV DBT_SEND_ANONYMOUS_USAGE_STATS=false
ENTRYPOINT ["python", "-u", "publish_snapshot.py"]
CMD ["run", "retail"]

FROM runtime AS local
COPY domains/techops/tickets.csv ./fixtures/tickets.csv
