"""Run and publish versioned snapshots, manually or on an hourly schedule."""

import argparse
from graphlib import TopologicalSorter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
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
import quality
import replay
import ticket_source
from release_digest import release_digest, verify_stored_release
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
        connect_timeout=10, options="-c timezone=UTC",
    )


def publish(warehouse, dataset, coverage, run_id, guard=None):
    covered_from, covered_to, data_as_of = coverage
    select_events = sql.SQL("""
        SELECT metric_key, event_key, biz_date, scope_key, amount_minor, entity_key
        FROM {}
    """).format(sql.Identifier(dataset.schema, dataset.model))
    with warehouse.transaction():
        warehouse.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        if guard:
            guard(coverage, select_events)
        digest = release_digest(warehouse, coverage, select_events)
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
        else:
            verify_stored_release(warehouse, release[0], digest)

        switched = warehouse.execute(
            """
            INSERT INTO metrics_pub.active_release AS active (workspace_slug, dataset_slug, release_id)
            VALUES (%s, %s, %s)
            ON CONFLICT (workspace_slug, dataset_slug) DO UPDATE
            SET release_id = EXCLUDED.release_id,
                revision = active.revision + (active.release_id <> EXCLUDED.release_id)::int
            WHERE active.resume_release_id IS NULL
            """,
            (dataset.workspace, dataset.key, release[0]),
        )
        if switched.rowcount != 1:
            raise InputRejected("RELEASE_PINNED", "Historical release is pinned")
        warehouse.execute(
            """
            UPDATE metrics_pub.pipeline_run SET status = 'SUCCEEDED', release_id = %s,
                finished_at = clock_timestamp() WHERE id = %s
            """,
            (release[0], run_id),
        )

    return release[0]


def start_run(warehouse, dataset, scheduled_for, backfill_id=None):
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
            (workspace_slug, dataset_slug, scheduled_for, attempt, backfill_id, status, phase)
        VALUES (%s, %s, %s, %s, %s, 'RUNNING', 'extract') RETURNING id
        """,
        (*ids, scheduled_for, attempt, backfill_id),
    ).fetchone()[0]


def build(name, dataset, warehouse, run_id):
    project = Path("projects") / name
    with TemporaryDirectory() as output:
        result = subprocess.run(
            ["dbt", "build", "--project-dir", str(project), "--profiles-dir", ".", "--target-path", output],
            timeout=600, env={**os.environ, "DBT_TARGET_SCHEMA": dataset.schema},
        )
        quality.record(warehouse, run_id, project, dataset.model, output, result.returncode)


def lock_dataset(warehouse, dataset):
    return warehouse.execute(
        "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", (f"{dataset.workspace}/{dataset.key}",)
    ).fetchone()[0]


def flow_config(dataset):
    with psycopg.connect(
        host=os.environ["WAREHOUSE_HOST"], dbname="platform", user="warehouse_writer",
        password=os.environ["DBT_ENV_SECRET_WAREHOUSE_PASSWORD"], connect_timeout=5,
    ) as platform:
        row = platform.execute(
            "SELECT hours, plan, revision FROM flow_schedule WHERE workspace=%s AND dataset=%s",
            (dataset.workspace, dataset.key),
        ).fetchone()
    return row or (1, None, 0)


def schedule_due(dataset, hour, config=None):
    hours = (config or flow_config(dataset))[0]
    return hours > 0 and (hour.hour + 8) % 24 % hours == 0


def ordered_nodes(plan):
    gates = plan["gates"] if plan else []
    parents = {0: set(), 1: {0}, 2: {1}}
    for index in range(3, 3 + len(gates)):
        parents[index] = set()
    for link in plan["links"] if plan else []:
        parents[link["target"]].add(link["source"])
    order = list(TopologicalSorter(parents).static_order())
    if order[0] != 0 or order[-1] != 2:
        raise InputRejected("INVALID_PLAN", "Missing input or publication dependency")
    return [None if i == 1 else gates[i - 3] for i in order[1:-1]]


def run(name, scheduled_for=None, *, resnapshot=False):
    dataset = DATASETS[name]
    with connect_warehouse() as warehouse:
        if not lock_dataset(warehouse, dataset):
            if scheduled_for is None:
                raise RuntimeError(f"{name} already has a running snapshot")
            return
        if warehouse.execute("""
            SELECT 1 FROM metrics_pub.active_release
            WHERE workspace_slug = %s AND dataset_slug = %s AND resume_release_id IS NOT NULL
            """, (dataset.workspace, dataset.key)).fetchone():
            if scheduled_for is None:
                raise InputRejected("RELEASE_PINNED", "Resume publication before running this dataset")
            return
        config = flow_config(dataset)
        if scheduled_for is not None and not schedule_due(dataset, scheduled_for, config):
            return
        run_id = start_run(warehouse, dataset, scheduled_for)
        if run_id is None:
            return
        execute_run(name, dataset, warehouse, run_id, resnapshot, config=config)


def execute_run(name, dataset, warehouse, run_id, resnapshot=False, guard=None, config=None):
    print(f"Started {dataset.workspace}/{dataset.key} batch {run_id}")
    def record(label, kind, actual=None, threshold=None, passed=True):
        warehouse.execute("""
            INSERT INTO metrics_pub.flow_event(run_id,revision,node_name,kind,actual,threshold,passed)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
        """, (run_id, revision, label, kind, actual, threshold, passed))

    try:
        _, plan, revision = config or flow_config(dataset)
        nodes = ordered_nodes(plan)
        batch = ingest.extract(warehouse, dataset, run_id, resnapshot)
        print(f"Ingested {batch.mode}: {batch.rows} rows, revisions {batch.lower} -> {batch.upper}")
        record("数据接入", "EXTRACT", batch.rows)
        for gate in nodes:
            if gate is None:
                build(name, dataset, warehouse, run_id)
                record("清洗与校验", "BUILD")
                continue
            kind, threshold = gate["kind"], gate["threshold"]
            if kind in ("SQL_MIN", "SQL_MAX"):
                actual = warehouse.execute("SELECT metrics_pub.flow_scalar(%s,%s)",
                                           (run_id, gate["sql"])).fetchone()[0]
                if actual is None:
                    raise InputRejected("INVALID_PLAN", "Unsupported SQL check")
            else:
                actual = {"MIN_ROWS": batch.rows, "MAX_ROWS": batch.rows,
                          "MIN_DAYS": (batch.coverage[1] - batch.coverage[0]).days + 1}[kind]
            passed = actual <= threshold if kind in ("MAX_ROWS", "SQL_MAX") else actual >= threshold
            record(gate["name"], kind, actual, threshold, passed)
            if not passed:
                raise InputRejected("FLOW_GATE_FAILED", "Custom input check failed")
        warehouse.execute("UPDATE metrics_pub.pipeline_run SET phase = 'publish' WHERE id = %s", (run_id,))
        release = publish(warehouse, dataset, batch.coverage, run_id, guard)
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
    default = "" if os.getenv("PLATFORM_LIVE") == "1" else ",".join(DATASETS)
    for name in os.getenv("PLATFORM_DATASETS", default).split(","):
        if not name:
            continue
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
        if os.getenv("PLATFORM_LIVE") == "1":
            raise RuntimeError("Sample import disabled")
        ticket_source.seed()
    elif args.command == "history":
        history(args.limit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
