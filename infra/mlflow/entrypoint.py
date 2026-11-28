"""Create the `mlflow` database if it doesn't exist yet, then exec `mlflow server`.

The Postgres container only runs init scripts on an empty volume, so an existing install
would never get the database; creating it here keeps `make infra` idempotent.
"""

import os
import sys
import time
from urllib.parse import quote

import psycopg
from psycopg import sql

host, port = os.environ.get("PGHOST", "postgres"), os.environ.get("PGPORT", "5432")
user, password = os.environ["POSTGRES_USER"], os.environ["POSTGRES_PASSWORD"]
db = os.environ.get("MLFLOW_DB", "mlflow")

for attempt in range(30):
    try:
        conn = psycopg.connect(host=host, port=port, user=user, password=password,
                               dbname=os.environ.get("POSTGRES_DB", "postgres"), autocommit=True)
        break
    except psycopg.OperationalError as e:
        print(f"waiting for postgres ({e.__class__.__name__})", flush=True)
        time.sleep(2)
else:
    sys.exit("postgres not reachable")

with conn.cursor() as cur:
    cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db,))
    if not cur.fetchone():
        cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db)))
        print(f"created database {db}", flush=True)
conn.close()

store = f"postgresql+psycopg://{quote(user, safe='')}:{quote(password, safe='')}@{host}:{port}/{db}"
args = ["mlflow", "server", "--host", "0.0.0.0", "--port", "5000",
        "--backend-store-uri", store,
        "--artifacts-destination", "/mlartifacts", "--serve-artifacts",
        "--allowed-hosts", os.environ.get("MLFLOW_ALLOWED_HOSTS", "localhost:*,127.0.0.1:*,mlflow:*"),
        "--workers", os.environ.get("MLFLOW_WORKERS", "2")]
os.execvp(args[0], args)
