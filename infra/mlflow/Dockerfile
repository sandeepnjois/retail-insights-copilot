# MLflow tracking server for agent observability (traces of every chat turn).
# The official image plus the Postgres driver; traces live in their own `mlflow` database
# on the same Postgres instance as the app (created on first start by entrypoint.py).
FROM ghcr.io/mlflow/mlflow:v3.18.0

RUN pip install --no-cache-dir "psycopg[binary]>=3.2,<4"

COPY entrypoint.py /opt/mlflow/entrypoint.py
ENTRYPOINT ["python", "/opt/mlflow/entrypoint.py"]
