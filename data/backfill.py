"""Dispatch approved date-bounded repairs through the normal quality and publication path."""
import os
import time

import psycopg
from psycopg import sql

import publish_snapshot as pipeline
import intake
from snapshot_errors import InputRejected


def check_access(platform, operation):
    row = platform.execute("SELECT authorized FROM backfill_dispatch WHERE id = %s", (operation,)).fetchone()
    if row != (True,):
        raise InputRejected("ACCESS_REVOKED", "Both operators must remain authorized")


def check_version(warehouse, dataset, release, revision, start, end):
    row = warehouse.execute("""
        SELECT r.covered_from, r.covered_to FROM metrics_pub.active_release a
        JOIN metrics_pub.release r ON r.id = a.release_id
        WHERE a.workspace_slug = %s AND a.dataset_slug = %s AND a.release_id = %s
          AND a.revision = %s AND a.resume_release_id IS NULL AND r.covered_from <= %s AND r.covered_to >= %s
    """, (dataset.workspace, dataset.key, release, revision, start, end)).fetchone()
    if not row:
        raise InputRejected("VERSION_CONFLICT", "Release changed or pinned")
    return row


def check_dates(warehouse, events, release, start, end):
    # Compare multisets in both directions, including deleted and relocated events.
    changed = warehouse.execute(sql.SQL("""
        WITH old_rows AS (
            SELECT metric_key, event_key, biz_date, scope_key, amount_minor, entity_key
            FROM metrics_pub.metric_event WHERE release_id = %s AND biz_date NOT BETWEEN %s AND %s
        ), new_rows AS (
            SELECT * FROM ({}) candidate WHERE biz_date NOT BETWEEN %s AND %s
        )
        (TABLE old_rows EXCEPT ALL TABLE new_rows)
        UNION ALL
        (TABLE new_rows EXCEPT ALL TABLE old_rows) LIMIT 1
    """).format(events), (release, start, end, start, end)).fetchone()
    if changed:
        raise InputRejected("OUTSIDE_RANGE", "Other business dates changed")


def process(platform, warehouse, job):
    operation, name, key, start, end, release, revision = job
    dataset = pipeline.DATASETS.get(name)
    if not dataset or dataset.key != key:
        return None, "UNKNOWN_DATASET"
    if not pipeline.lock_dataset(warehouse, dataset):
        return None

    # Holding the session lock proves that a previous RUNNING owner has disconnected.
    warehouse.execute("""
        UPDATE metrics_pub.pipeline_run SET status = 'INTERRUPTED', finished_at = clock_timestamp(),
            error_kind = 'WorkerInterrupted' WHERE backfill_id = %s AND status = 'RUNNING'
    """, (operation,))
    receipt = warehouse.execute("""
        SELECT id, status, diagnostic_code FROM metrics_pub.pipeline_run WHERE backfill_id = %s
    """, (operation,)).fetchone()
    if receipt:
        batch, status, code = receipt
        return batch, None if status == "SUCCEEDED" else (code or status)

    def guard(coverage, events):
        bounds = check_version(warehouse, dataset, release, revision, start, end)
        if tuple(coverage[:2]) != bounds:
            raise InputRejected("OUTSIDE_RANGE", "Source coverage changed")
        check_dates(warehouse, events, release, start, end)
        check_access(platform, operation)

    batch = None
    try:
        check_access(platform, operation)
        check_version(warehouse, dataset, release, revision, start, end)
        batch = pipeline.start_run(warehouse, dataset, None, operation)
        pipeline.execute_run(name, dataset, warehouse, batch, guard=guard)
        return batch, None
    except InputRejected as error:
        return batch, error.code


def dispatch(platform):
    with platform.transaction():
        jobs = platform.execute("""
            SELECT d.id, d.workspace, d.dataset, d.date_from, d.date_to, d.expected_release_id, d.expected_revision
            FROM backfill_dispatch d JOIN backfill b ON b.id = d.id
            WHERE b.status = 'APPROVED' ORDER BY b.created_at LIMIT 20 FOR UPDATE OF b SKIP LOCKED
        """).fetchall()
        for job in jobs:
            with pipeline.connect_warehouse() as warehouse:
                result = process(platform, warehouse, job)
                if result is None:
                    continue
                batch, error = result
                platform.execute("""
                    UPDATE backfill SET status = %s, batch_id = %s, error_code = %s WHERE id = %s
                """, ("FAILED" if error else "SUCCEEDED", batch, error, job[0]))
                return True
    return False


if __name__ == "__main__":
    while True:
        try:
            with psycopg.connect(host=os.environ["PLATFORM_HOST"], dbname="platform", user="release_worker",
                                 password=os.environ["RELEASE_WORKER_PASSWORD"], autocommit=True,
                                 connect_timeout=5) as connection:
                while True:
                    repaired = dispatch(connection)
                    if not intake.dispatch(connection) and not repaired:
                        time.sleep(2)
        except Exception as error:
            print("Backfill dispatch interrupted:", type(error).__name__)
            time.sleep(5)
