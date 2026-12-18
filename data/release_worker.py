"""Apply operator requests under the same dataset lock used by publication."""

import os
import time

import psycopg

from release_digest import verify_stored_release
from snapshot_errors import InputRejected


def connect(database):
    return psycopg.connect(host=os.environ[f"{database.upper()}_HOST"], dbname=database,
                           user="release_worker", password=os.environ["RELEASE_WORKER_PASSWORD"],
                           options="-c timezone=UTC -c statement_timeout=60000 -c lock_timeout=3000",
                           autocommit=True, connect_timeout=5)


def authorized(platform, operation_id):
    return platform.execute("SELECT authorized FROM release_dispatch WHERE id = %s",
                            (operation_id,)).fetchone() == (True,)


def switch(platform, warehouse, operation):
    operation_id, workspace, dataset, action, expected, revision, target = operation
    if not authorized(platform, operation_id):
        return "ACCESS_REVOKED"
    active = warehouse.execute("""
        SELECT release_id, revision, resume_release_id FROM metrics_pub.active_release
        WHERE workspace_slug = %s AND dataset_slug = %s FOR UPDATE
    """, (workspace, dataset)).fetchone()
    resume = target if action == "RESUME" else None
    if active != (expected, revision, resume):
        return "VERSION_CONFLICT"
    releases = warehouse.execute("""
        SELECT candidate.release_id, r.digest
        FROM metrics_pub.release_candidate candidate
        JOIN metrics_pub.release r ON r.id = candidate.release_id
        WHERE candidate.workspace_slug = %s AND candidate.dataset_slug = %s
          AND candidate.release_id IN (%s, %s)
    """, (workspace, dataset, expected, target)).fetchall()
    if len(releases) != 2:
        return "RELEASE_UNAVAILABLE"
    try:
        verify_stored_release(warehouse, target, dict(releases)[target])
    except InputRejected:
        return "INTEGRITY_FAILED"
    if not authorized(platform, operation_id):
        return "ACCESS_REVOKED"
    warehouse.execute("""
        UPDATE metrics_pub.active_release
        SET release_id = %s, revision = revision + 1, resume_release_id = %s
        WHERE workspace_slug = %s AND dataset_slug = %s
    """, (target, expected if action == "ROLLBACK" else None, workspace, dataset))
    return None


def apply(platform, warehouse, operation):
    operation_id, workspace, dataset, *_ = operation
    with warehouse.transaction():
        if not warehouse.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0))",
                                 (f"{workspace}/{dataset}",)).fetchone()[0]:
            return False, None
        receipt = warehouse.execute("""
            SELECT operation_id, workspace_slug, dataset_slug, action, expected_release_id,
                   expected_revision, target_release_id, error_code
            FROM metrics_pub.release_receipt WHERE operation_id = %s
        """, (operation_id,)).fetchone()
        if receipt:
            if receipt[:-1] != operation:
                return True, "RECEIPT_MISMATCH"
            return True, receipt[-1]
        error = switch(platform, warehouse, operation)
        warehouse.execute("""
            INSERT INTO metrics_pub.release_receipt
                (operation_id, workspace_slug, dataset_slug, action, expected_release_id,
                 expected_revision, target_release_id, error_code)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, (*operation, error))
        return True, error


def dispatch(platform, warehouse):
    # Hold the platform row until the warehouse transaction (including the receipt) commits.
    # If the process dies before acknowledgement, delivery resumes from that receipt.
    with platform.transaction():
        pending = platform.execute("""
            SELECT id FROM release_operation WHERE status = 'PENDING'
            ORDER BY created_at, id LIMIT 20 FOR UPDATE SKIP LOCKED
        """).fetchall()
        for (operation_id,) in pending:
            operation = platform.execute("""
                SELECT id, workspace_slug, dataset_slug, action, expected_release_id,
                       expected_revision, target_release_id
                FROM release_dispatch WHERE id = %s
            """, (operation_id,)).fetchone()
            processed, error = apply(platform, warehouse, operation)
            if not processed:
                continue
            platform.execute("""
                UPDATE release_operation SET status = %s, error_code = %s, finished_at = clock_timestamp()
                WHERE id = %s
            """, ("FAILED" if error else "SUCCEEDED", error, operation_id))
            return True
    return False


def main():
    while True:
        try:
            with connect("platform") as platform, connect("warehouse") as warehouse:
                while True:
                    if not dispatch(platform, warehouse):
                        time.sleep(2)
        except psycopg.Error as error:
            print(f"Release dispatch unavailable ({type(error).__name__}), retrying")
            time.sleep(5)


if __name__ == "__main__":
    main()
