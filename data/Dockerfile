FROM python:3.12-slim
WORKDIR /app
COPY data/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY data/publish_snapshot.py .
COPY data/profiles.yml .
COPY domains/retail/dbt ./dbt
ENV DBT_SEND_ANONYMOUS_USAGE_STATS=false
CMD ["python", "-u", "publish_snapshot.py"]
