"""Exercise intake guards in the disposable Compose stack, rolling back both databases."""
from contextlib import ExitStack, nullcontext
import json
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg

import intake


class IntakeSafety(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.platform = stack.enter_context(psycopg.connect(
            host="postgres", dbname="platform", user="platform_app",
            password=os.getenv("PLATFORM_DB_PASSWORD", "local-platform-only"), autocommit=True))
        self.warehouse = stack.enter_context(intake.connect_warehouse())
        stack.enter_context(self.platform.transaction(force_rollback=True))
        stack.enter_context(self.warehouse.transaction(force_rollback=True))
        stack.enter_context(patch.object(intake, "connect_warehouse", side_effect=lambda: nullcontext(self.warehouse)))
        self.assertFalse(self.platform.execute("SELECT 1 FROM intake_dispatch").fetchall())
        self.actor, self.space = self.platform.execute("""
            SELECT actor,w.id FROM intake_operators CROSS JOIN workspace w WHERE w.slug='retail' LIMIT 1
        """).fetchone()
        stock = next(p for p in json.loads(intake.PROFILES.read_text()) if p["id"] == "retail-inventory")
        self.connection = self.platform.execute("""
            INSERT INTO intake_connection(name,profile,profile_hash,actor)
            VALUES (%s,'retail-inventory',%s,%s) RETURNING id
        """, (str(uuid4()), intake.profile_hash(stock), self.actor)).fetchone()[0]
        self.plan = self.platform.execute("""
            INSERT INTO intake_plan(request_key,name,connection_id,actor,created_by,source_table,
                                    mapping,interval_hours,next_run_at)
            VALUES (gen_random_uuid(),%s,%s,%s,%s,'stock','{"sku":"product","on_hand":"units"}',
                    6,statement_timestamp()-interval '49 hours') RETURNING id
        """, (str(uuid4()), self.connection, self.actor, self.actor)).fetchone()[0]

    def enqueue(self):
        self.assertEqual(self.platform.execute("SELECT enqueue_intake_plans()").fetchone(), (1,))
        self.key, = self.platform.execute("""
            SELECT request_key FROM intake_job WHERE plan_id=%s AND scheduled_for BETWEEN
            statement_timestamp()-interval '2 hours' AND statement_timestamp()
        """, (self.plan,)).fetchone()
        self.target = "intake_stage.snapshot_" + self.key.hex

    def outcome(self, expected):
        self.assertTrue(intake.dispatch(self.platform))
        result = self.platform.execute("""
            SELECT status,error_code,row_count FROM intake_job WHERE request_key=%s
        """, (self.key,)).fetchone()
        if expected is None:
            self.assertEqual(result, ("SUCCEEDED", None, 4))
        else:
            self.assertEqual(result, ("FAILED", expected, None))
            self.assertEqual(self.warehouse.execute("SELECT to_regclass(%s)", (self.target,)).fetchone(), (None,))
            self.assertFalse(self.warehouse.execute(
                "SELECT 1 FROM intake_stage.receipt WHERE request_key=%s", (self.key,)).fetchall())

    def test_only_one_pending_and_reconcile_after_lost_confirmation(self):
        self.enqueue()
        self.platform.execute("""
            UPDATE intake_plan SET next_run_at=statement_timestamp()-interval '1 hour' WHERE id=%s
        """, (self.plan,))
        self.assertEqual(self.platform.execute("SELECT enqueue_intake_plans()").fetchone(), (0,))
        self.outcome(None)
        # Simulate the warehouse commit surviving a lost platform acknowledgement.
        self.platform.execute("""
            UPDATE intake_job SET status='QUEUED',row_count=NULL,finished_at=NULL WHERE request_key=%s
        """, (self.key,))
        self.platform.execute("UPDATE intake_connection SET enabled=false WHERE id=%s", (self.connection,))
        with patch.object(intake, "snapshot", side_effect=AssertionError("Duplicate COPY")):
            self.outcome(None)

    def test_revoked_operator_pauses_plan_even_if_access_returns(self):
        self.platform.execute("DELETE FROM access_admin WHERE principal_id=%s AND workspace_id=%s",
                              (self.actor, self.space))
        self.platform.execute("INSERT INTO access_admin(workspace_id,principal_id) VALUES (%s,%s)",
                              (self.space, self.actor))
        self.assertEqual(self.platform.execute("""
            SELECT enabled,revision,next_run_at FROM intake_plan WHERE id=%s
        """, (self.plan,)).fetchone(), (False, 2, None))
        self.assertEqual(self.platform.execute("SELECT enqueue_intake_plans()").fetchone(), (0,))

    def test_revocation_during_copy_rolls_back_snapshot_and_receipt(self):
        self.enqueue()
        original = intake.check_access
        checks = []

        def revoke_on_second_check(platform, job):
            checks.append(job)
            if len(checks) == 2:
                platform.execute("DELETE FROM release_operator WHERE principal_id=%s AND workspace_id=%s",
                                 (self.actor, self.space))
            return original(platform, job)

        with patch.object(intake, "check_access", side_effect=revoke_on_second_check):
            self.outcome("ACCESS_REVOKED")
        self.assertEqual(len(checks), 2)

    def test_profile_drift_blocks_old_registration(self):
        self.enqueue()
        self.platform.execute("UPDATE intake_connection SET profile_hash=repeat('0',64) WHERE id=%s",
                              (self.connection,))
        self.outcome("PROFILE_CHANGED")

    def test_pause_and_resume_does_not_revive_pending_job(self):
        self.enqueue()
        self.platform.execute("UPDATE intake_plan SET revision=revision+2 WHERE id=%s", (self.plan,))
        self.outcome("PLAN_PAUSED")

    def test_reenabling_connection_does_not_revive_pending_job(self):
        self.enqueue()
        self.platform.execute("UPDATE intake_connection SET revision=revision+2 WHERE id=%s", (self.connection,))
        self.outcome("DISABLED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
