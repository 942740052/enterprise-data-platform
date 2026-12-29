"""Exercise approval revocation and crash recovery without persisting changes."""
from contextlib import ExitStack
import os
import unittest
from uuid import uuid4

import psycopg

import backfill
import publish_snapshot as pipeline


class BackfillSafety(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.platform = stack.enter_context(psycopg.connect(
            host="postgres", dbname="platform", user="platform_app",
            password=os.getenv("PLATFORM_DB_PASSWORD", "local-platform-only"), autocommit=True))
        self.warehouse = stack.enter_context(pipeline.connect_warehouse())
        stack.enter_context(self.platform.transaction(force_rollback=True))
        stack.enter_context(self.warehouse.transaction(force_rollback=True))
        self.dataset = pipeline.DATASETS["retail"]
        self.operation = uuid4()
        release, revision, start, end = self.warehouse.execute("""
            SELECT a.release_id, a.revision, r.covered_from, r.covered_to
            FROM metrics_pub.active_release a JOIN metrics_pub.release r ON r.id = a.release_id
            WHERE a.workspace_slug = 'retail' AND a.dataset_slug = 'trade_day'
        """).fetchone()
        self.release = release
        self.platform.execute("""
            INSERT INTO backfill (id, workspace_id, dataset_id, requester, requester_name, request_key,
                                  expected_release_id, expected_revision, date_from, date_to, reason)
            SELECT %s, w.id, d.id, min(o.principal_id), 'requester', %s, %s, %s, %s, %s, 'test'
            FROM workspace w JOIN metric_dataset d ON d.workspace_id = w.id
            JOIN release_operator o ON o.workspace_id = w.id
            WHERE w.slug = 'retail' AND d.slug = 'trade_day' GROUP BY w.id, d.id
        """, (self.operation, uuid4(), release, revision, start, end))
        self.actor, self.workspace = self.platform.execute("""
            UPDATE backfill b SET status = 'APPROVED', reviewer_name = 'reviewer',
                reviewer = (SELECT max(principal_id) FROM release_operator WHERE workspace_id = b.workspace_id)
            WHERE id = %s RETURNING reviewer, workspace_id
        """, (self.operation,)).fetchone()

    def execute(self):
        job = self.platform.execute("""
            SELECT id, workspace, dataset, date_from, date_to, expected_release_id, expected_revision
            FROM backfill_dispatch WHERE id = %s
        """, (self.operation,)).fetchone()
        return backfill.process(self.platform, self.warehouse, job)

    def test_reviewer_revoked(self):
        self.platform.execute("DELETE FROM release_operator WHERE principal_id = %s AND workspace_id = %s",
                              (self.actor, self.workspace))
        self.assertEqual(self.execute(), (None, "ACCESS_REVOKED"))

    def test_changed_revision(self):
        self.warehouse.execute("UPDATE metrics_pub.active_release SET revision = revision + 1 WHERE workspace_slug = 'retail'")
        self.assertEqual(self.execute(), (None, "VERSION_CONFLICT"))

    def test_lost_worker(self):
        batch = pipeline.start_run(self.warehouse, self.dataset, None, self.operation)
        self.assertEqual(self.execute(), (batch, "INTERRUPTED"))
        self.assertEqual(self.execute(), (batch, "INTERRUPTED"))

    def test_lost_confirmation(self):
        batch = pipeline.start_run(self.warehouse, self.dataset, None, self.operation)
        self.warehouse.execute("""
            UPDATE metrics_pub.pipeline_run SET status = 'SUCCEEDED', release_id = %s,
                finished_at = clock_timestamp() WHERE id = %s
        """, (self.release, batch))
        self.assertEqual(self.execute(), (batch, None))
        self.assertEqual(self.execute(), (batch, None))


if __name__ == "__main__":
    unittest.main(verbosity=2)
