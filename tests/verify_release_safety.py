"""Isolated fault injection in the seeded Compose stack. Roll back both database transactions."""

from contextlib import ExitStack
import os
import unittest
from uuid import uuid4

import psycopg
import release_worker


class ReleaseSafety(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.platform = stack.enter_context(psycopg.connect(
            host="postgres", dbname="platform", user="platform_app",
            password=os.getenv("PLATFORM_DB_PASSWORD", "local-platform-only"), autocommit=True,
        ))
        self.warehouse = stack.enter_context(psycopg.connect(
            host="postgres", dbname="warehouse", user="warehouse_writer",
            password=os.getenv("WAREHOUSE_WRITER_PASSWORD", "local-warehouse-writer-only"), autocommit=True,
        ))
        stack.enter_context(self.platform.transaction(force_rollback=True))
        stack.enter_context(self.warehouse.transaction(force_rollback=True))
        current, revision, self.target = self.warehouse.execute("""
            SELECT active.release_id, active.revision, candidate.release_id
            FROM metrics_pub.active_release active
            JOIN metrics_pub.release_candidate candidate USING (workspace_slug, dataset_slug)
            WHERE active.workspace_slug = 'techops' AND active.resume_release_id IS NULL
              AND active.release_id <> candidate.release_id
            ORDER BY batch_id DESC LIMIT 1
        """).fetchone()
        self.original = current, revision
        self.operation = (uuid4(), "techops", "ticket_day", "ROLLBACK", current, revision, self.target)
        self.actor, self.workspace = self.platform.execute("""
            INSERT INTO release_operation (id, workspace_id, dataset_id, principal_id, actor_name,
                action, idempotency_key, expected_release_id, expected_revision, target_release_id, reason)
            SELECT %s, w.id, d.id, ro.principal_id, 'test', 'ROLLBACK', %s, %s, %s, %s, 'dispatch probe'
            FROM workspace w JOIN metric_dataset d ON w.id = d.workspace_id
            JOIN release_operator ro ON w.id = ro.workspace_id
            WHERE w.slug = 'techops' AND d.slug = 'ticket_day' LIMIT 1
            RETURNING principal_id, workspace_id
        """, (self.operation[0], uuid4(), current, revision, self.target)).fetchone()

    def reject(self, code):
        self.assertEqual(release_worker.apply(self.platform, self.warehouse, self.operation), (True, code))
        self.assertEqual(self.warehouse.execute("""
            SELECT release_id, revision FROM metrics_pub.active_release WHERE workspace_slug = 'techops'
        """).fetchone(), self.original)

    def test_revocation_before_execution(self):
        self.platform.execute("DELETE FROM release_operator WHERE principal_id = %s AND workspace_id = %s",
                              (self.actor, self.workspace))
        self.reject("ACCESS_REVOKED")

    def test_damaged_release(self):
        self.warehouse.execute("""
            UPDATE metrics_pub.metric_event SET amount_minor = amount_minor + 1
            WHERE release_id = %s AND metric_key = 'avg_resolution_minutes@1'
        """, (self.target,))
        self.reject("INTEGRITY_FAILED")

    def test_busy_dataset_defers_then_rechecks_revision(self):
        with release_worker.connect("warehouse") as publisher, publisher.transaction():
            publisher.execute("SELECT pg_advisory_xact_lock(hashtextextended('techops/ticket_day', 0))")
            self.assertEqual(release_worker.apply(self.platform, self.warehouse, self.operation), (False, None))
        self.warehouse.execute("UPDATE metrics_pub.active_release SET revision = revision + 1 WHERE workspace_slug = 'techops'")
        self.original = self.original[0], self.original[1] + 1
        self.reject("VERSION_CONFLICT")

    def test_missing_check_results(self):
        self.warehouse.execute("""
            DELETE FROM metrics_pub.quality_result WHERE run_id IN
                (SELECT id FROM metrics_pub.pipeline_run WHERE release_id = %s)
                AND rule_code = 'reconcile_ticket_events'
        """, (self.target,))
        self.reject("RELEASE_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main(verbosity=2)
