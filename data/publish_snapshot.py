"""Run and publish versioned snapshots, manually or on an hourly schedule."""

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
from types import ModuleType

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

import ingest
import postgres_source
import replay
import ticket_source
from snapshot_errors import InputRejected

RETRY_DELAY = timedelta(minutes=1)
MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class Dataset:
    workspace: str
    key: str
    schema: str
    model: str
    source: ModuleType


DATASETS = {
    "retail": Dataset("retail", "trade_day", "retail_build_trade", "trade_metric_events", postgres_source),
    "techops": Dataset("techops", "ticket_day", "techops_build_service_desk", "ticket_metric_events", ticket_source),
}


def connect_warehouse():
    return psycopg.connect(
        host=os.environ["WAREHOUSE_HOST"], dbname="warehouse", user="warehouse_writer",
        password=os.environ["DBT_ENV_SECRET_WAREHOUSE_PASSWORD"], autocommit=True,
        connect_timeout=10,
    )


def publish(warehouse, dataset, coverage, run_id):
    covered_from, covered_to, data_as_of = coverage
    fingerprint = sha256(json.dumps(coverage, default=str).encode())
    select_events = sql.SQL("""
        SELECT metric_key, event_key, biz_date, scope_key, amount_minor, entity_key
        FROM {}
    """).format(sql.Identifier(dataset.schema, dataset.model))
    with warehouse.transaction():
        warehouse.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        with warehouse.cursor(name="release_fingerprint") as events:
            events.execute(select_events + sql.SQL(" ORDER BY metric_key, event_key"))
            for event in events:
                if not covered_from <= event[2] <= covered_to:
                    raise InputRejected("SOURCE_COVERAGE_INVALID", "A modeled event falls outside source coverage")
                fingerprint.update(json.dumps(event, default=str).encode() + b"\n")

        digest = fingerprint.hexdigest()
        release = warehouse.execute(
            """
            SELECT id FROM metrics_pub.release
            WHERE workspace_slug = %s AND dataset_slug = %s AND digest = %s
            """,
            (dataset.workspace, dataset.key, digest),
        ).fetchone()
        if release is None:
            release = warehouse.execute(
                """
                INSERT INTO metrics_pub.release
                    (workspace_slug, dataset_slug, digest, covered_from, covered_to, data_as_of)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (dataset.workspace, dataset.key, digest, covered_from, covered_to, data_as_of),
            ).fetchone()
            warehouse.execute(
                sql.SQL("""
                    INSERT INTO metrics_pub.metric_event
                        (release_id, metric_key, event_key, biz_date, scope_key, amount_minor, entity_key)
                    SELECT {}, modeled.* FROM ({}) AS modeled
                """).format(sql.Literal(release[0]), select_events)
            )

        warehouse.execute(
            """
            INSERT INTO metrics_pub.active_release (workspace_slug, dataset_slug, release_id)
            VALUES (%s, %s, %s)
            ON CONFLICT (workspace_slug, dataset_slug) DO UPDATE SET release_id = EXCLUDED.release_id
            """,
            (dataset.workspace, dataset.key, release[0]),
        )
        warehouse.execute(
            """
            UPDATE metrics_pub.pipeline_run SET status = 'SUCCEEDED', release_id = %s,
                finished_at = clock_timestamp() WHERE id = %s
            """,
            (release[0], run_id),
        )

    return release[0]


def start_run(warehouse, dataset, scheduled_for):
    ids = (dataset.workspace, dataset.key)
    # An acquired dataset lock proves that a previous RUNNING attempt lost its worker.
    warehouse.execute(
        """
        UPDATE metrics_pub.pipeline_run SET status = 'INTERRUPTED', finished_at = clock_timestamp(),
            error_kind = 'WorkerInterrupted'
        WHERE workspace_slug = %s AND dataset_slug = %s AND status = 'RUNNING'
        """,
        ids,
    )
    attempt = 1
    if scheduled_for is not None:
        previous = warehouse.execute(
            """
            SELECT attempt, status, finished_at FROM metrics_pub.pipeline_run
            WHERE workspace_slug = %s AND dataset_slug = %s AND scheduled_for = %s
            ORDER BY attempt DESC LIMIT 1
            """,
            (*ids, scheduled_for),
        ).fetchone()
        if previous:
            if (previous[1] == "SUCCEEDED" or previous[0] >= MAX_ATTEMPTS
                    or datetime.now(timezone.utc) < previous[2] + RETRY_DELAY):
                return None
            attempt = previous[0] + 1
    return warehouse.execute(
        """
        INSERT INTO metrics_pub.pipeline_run
            (workspace_slug, dataset_slug, scheduled_for, attempt, status, phase)
        VALUES (%s, %s, %s, %s, 'RUNNING', 'extract') RETURNING id
        """,
        (*ids, scheduled_for, attempt),
    ).fetchone()[0]


def build(name, dataset):
    with TemporaryDirectory() as output:
        try:
            subprocess.run(
                ["dbt", "build", "--project-dir", f"projects/{name}", "--profiles-dir", ".",
                 "--target-path", output],
                check=True, timeout=600, env={**os.environ, "DBT_TARGET_SCHEMA": dataset.schema},
            )
        except subprocess.CalledProcessError:
            try:
                results = json.loads((Path(output) / "run_results.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise InputRejected("BUILD_FAILED", "dbt build failed") from None
            if any(row["unique_id"].startswith("test.") and row["status"] == "fail" for row in results["results"]):
                raise InputRejected("DBT_TEST_FAILED", "A dbt quality test rejected the data") from None
            raise InputRejected("BUILD_FAILED", "dbt build failed") from None


def lock_dataset(warehouse, dataset):
    return warehouse.execute(
        "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", (f"{dataset.workspace}/{dataset.key}",)
    ).fetchone()[0]


def run(name, scheduled_for=None, *, resnapshot=False):
    dataset = DATASETS[name]
    with connect_warehouse() as warehouse:
        if not lock_dataset(warehouse, dataset):
            if scheduled_for is None:
                raise RuntimeError(f"{name} already has a running snapshot")
            return
        run_id = start_run(warehouse, dataset, scheduled_for)
        if run_id is None:
            return
        print(f"Started {dataset.workspace}/{dataset.key} batch {run_id}")
        try:
            batch = ingest.extract(warehouse, dataset, run_id, resnapshot)
            print(f"Ingested {batch.mode}: {batch.rows} rows, revisions {batch.lower} -> {batch.upper}")
            build(name, dataset)
            warehouse.execute("UPDATE metrics_pub.pipeline_run SET phase = 'publish' WHERE id = %s", (run_id,))
            release = publish(warehouse, dataset, batch.coverage, run_id)
        except Exception as error:
            code = error.code if isinstance(error, InputRejected) else None
            if isinstance(error, subprocess.TimeoutExpired):
                code = "BUILD_TIMEOUT"
            warehouse.execute(
                """
                UPDATE metrics_pub.pipeline_run SET status = 'FAILED', finished_at = clock_timestamp(),
                    error_kind = %s, diagnostic_code = %s WHERE id = %s AND status = 'RUNNING'
                """,
                (type(error).__name__, code, run_id),
            )
            raise
        print(f"Published {dataset.workspace}/{dataset.key} release {release} (batch {run_id})")


def tick():
    hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    failed = False
    for name in DATASETS:
        try:
            run(name, hour)
        except Exception as error:
            failed = True
            print(f"{name} batch failed ({type(error).__name__}); inspect batch history for the stage")
    return not failed


def history(limit):
    with connect_warehouse() as warehouse, warehouse.cursor(row_factory=dict_row) as cursor:
        cursor.execute("SELECT * FROM metrics_pub.pipeline_run ORDER BY id DESC LIMIT %s", (limit,))
        for row in cursor:
            print(json.dumps(row, default=str, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    manual = commands.add_parser("run")
    manual.add_argument("dataset", choices=DATASETS)
    manual.add_argument("--resnapshot", action="store_true", help="Rebuild the source baseline before resuming changes")
    verify = commands.add_parser("verify-archive", help="Replay raw batches into temporary tables and compare with ODS")
    verify.add_argument("dataset", choices=DATASETS)
    commands.add_parser("schedule")
    commands.add_parser("tick")
    commands.add_parser("seed-techops")
    log = commands.add_parser("history")
    log.add_argument("--limit", type=int, default=10, choices=range(1, 101), metavar="1..100")
    args = parser.parse_args()
    if args.command == "run":
        run(args.dataset, resnapshot=args.resnapshot)
    elif args.command == "verify-archive":
        dataset = DATASETS[args.dataset]
        with connect_warehouse() as warehouse:
            if not lock_dataset(warehouse, dataset):
                raise RuntimeError("Dataset is busy")
            print(json.dumps(replay.verify(warehouse, dataset)))
    elif args.command == "tick":
        return 0 if tick() else 1
    elif args.command == "schedule":
        while True:
            tick()
            time.sleep(10)
    elif args.command == "seed-techops":
        ticket_source.seed()
    elif args.command == "history":
        history(args.limit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
