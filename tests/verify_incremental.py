"""Run only against the local Compose fixtures with the scheduler stopped."""

from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
import subprocess
import sys
import unittest
from uuid import uuid4

import psycopg

import ingest
import replay
from publish_snapshot import DATASETS, connect_warehouse, run
from snapshot_errors import InputRejected


def writer():
    return psycopg.connect(host="retail-source", user="retail_seed", dbname="retail_source",
                           password="local-retail-seed-only", autocommit=True, connect_timeout=5)


def crash_after(target):
    # A real process exit skips Python context-manager cleanup and closes the DB session.
    script = f"""
import os
import ingest
import publish_snapshot

wrapped = {target}
def crash(*args, **kwargs):
    result = wrapped(*args, **kwargs)
    print(getattr(result, 'digest', result), flush=True)
    os._exit(73)

{target} = crash
publish_snapshot.run('retail')
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=90)
    if result.returncode != 73:
        raise AssertionError(result.stdout + result.stderr)
    return result.stdout.strip().splitlines()[-1]


class IncrementalTest(unittest.TestCase):
    def setUp(self):
        self.source = writer()
        self.addCleanup(self.source.close)
        self.warehouse = connect_warehouse()
        self.addCleanup(self.warehouse.close)
        self.key = str(uuid4())

    def progress(self):
        return ingest.checkpoint(self.warehouse, DATASETS["retail"])[1]

    def latest(self):
        return self.warehouse.execute("""
            SELECT id, status, sync_mode, input_rows, lower_revision, upper_revision, diagnostic_code
            FROM metrics_pub.pipeline_run_summary
            WHERE workspace_slug = 'retail' AND dataset_slug = 'trade_day' ORDER BY id DESC LIMIT 1
        """).fetchone()

    def active(self):
        return self.warehouse.execute("""
            SELECT release_id FROM metrics_pub.active_release
            WHERE workspace_slug = 'retail' AND dataset_slug = 'trade_day'
        """).fetchone()[0]

    def payment(self):
        return self.warehouse.execute("""
            SELECT payment_id, amount_minor FROM retail_ods_trade.payments WHERE order_id = %s
        """, (self.key,)).fetchall()

    def insert(self):
        self.source.execute("""
            INSERT INTO trade.payments VALUES (%s, %s, 'A', 'CNY', 'succeeded', '2026-11-01T12:00:00+08', 250)
        """, (self.key, self.key))

    def test_reject_changed_source_identity(self):
        original, initial = ingest.checkpoint(self.warehouse, DATASETS["retail"])
        replacement = uuid4()
        active = self.active()
        try:
            self.source.execute("UPDATE trade.feed_head SET source_epoch = %s", (replacement,))
            with self.assertRaises(InputRejected):
                run("retail")
            self.assertEqual(self.latest()[-1], "SOURCE_CURSOR_INVALID")
            self.assertEqual(self.active(), active)
            self.assertEqual(ingest.checkpoint(self.warehouse, DATASETS["retail"]), (original, initial))
        finally:
            self.source.execute("UPDATE trade.feed_head SET source_epoch = %s WHERE source_epoch = %s",
                                (original, replacement))

    def test_archive_detects_damaged_object(self):
        with closing(ingest.client()) as s3:
            archive = ingest.Archive(s3, "test", self.key)
            content = self.key.encode()
            key = f"{archive.prefix}/objects/{sha256(content).hexdigest()}"
            s3.put_object(Bucket=ingest.BUCKET, Key=key, Body=b"damaged")
            try:
                with self.assertRaises(InputRejected) as error:
                    archive.add("changes", BytesIO(content), 1)
                self.assertEqual(error.exception.code, "ARCHIVE_CHECKSUM")
            finally:
                s3.delete_object(Bucket=ingest.BUCKET, Key=key)

    def test_source_serialization_and_rollback(self):
        initial = self.progress()
        with writer() as other, self.source.transaction(force_rollback=True):
            self.insert()
            other.execute("SET lock_timeout = '300ms'")
            with self.assertRaises(psycopg.errors.LockNotAvailable):
                other.execute("UPDATE trade.refunds SET status = status WHERE refund_id = 'R1'")
            # A first load during an open transaction must see neither its revision nor its row.
            run("retail", resnapshot=True)
            self.assertEqual(self.latest()[2:6], ("snapshot", 6, None, str(initial)))
            self.assertEqual(self.payment(), [])
        self.assertEqual(self.source.execute("SELECT revision FROM trade.feed_head").fetchone()[0], initial)
        self.assertEqual(self.source.execute("""
            SELECT has_table_privilege('retail_reader', 'trade.changes', 'SELECT'),
                   has_table_privilege('retail_reader', 'trade.changes', 'DELETE'),
                   has_table_privilege('retail_reader', 'trade.feed_head', 'UPDATE')
        """).fetchone(), (True, False, False))

    def test_interruption_and_key_change(self):
        initial, active = self.progress(), self.active()
        try:
            with self.source.transaction():
                self.insert()
                self.source.execute("UPDATE trade.payments SET amount_minor = 375 WHERE payment_id = %s", (self.key,))
            raw_digest = crash_after("ingest.Archive.seal")
            first = self.latest()[0]
            self.assertEqual(self.progress(), initial)
            self.assertEqual(self.payment(), [])
            with closing(ingest.client()) as s3:
                key = f"retail/trade_day/manifests/{raw_digest}"
                with closing(s3.get_object(Bucket=ingest.BUCKET, Key=key)["Body"]) as body:
                    manifest = body.read()
                self.assertEqual(sha256(manifest).hexdigest(), raw_digest)
                self.assertEqual(json.loads(manifest)["parts"][0]["rows"], 2)

            crash_after("ingest.record")
            second = self.latest()[0]
            self.assertEqual(self.progress(), initial)
            self.assertEqual(self.payment(), [])
            self.assertEqual(self.active(), active)
            self.assertIsNone(self.warehouse.execute(
                "SELECT 1 FROM metrics_pub.ingest_batch WHERE ingest_digest = %s", (raw_digest,)
            ).fetchone())

            published = int(crash_after("publish_snapshot.publish"))
            self.assertNotEqual(published, active)
            self.assertEqual(self.active(), published)
            self.assertEqual(self.progress(), initial + 2)
            self.assertEqual(self.payment(), [(self.key, 375)])
            self.assertEqual(self.latest()[1:6], ("SUCCEEDED", "incremental", 2, str(initial), str(initial + 2)))
            self.assertEqual(self.warehouse.execute("""
                SELECT status, ingest_digest FROM metrics_pub.pipeline_run
                WHERE id IN (%s, %s, %s) ORDER BY id
            """, (first, second, self.latest()[0])).fetchall(),
                [("INTERRUPTED", None), ("INTERRUPTED", None), ("SUCCEEDED", raw_digest)])
            self.assertEqual(self.warehouse.execute("""
                SELECT amount_minor FROM metrics_pub.metric_event
                WHERE release_id = %s AND metric_key = 'paid_amount@1' AND event_key = %s
            """, (published, self.key)).fetchall(), [(375,)])
            run("retail")
            self.assertEqual(self.active(), published)
            self.assertEqual(self.latest()[2:6], ("incremental", 0, str(initial + 2), str(initial + 2)))

            self.source.execute("UPDATE trade.payments SET payment_id = %s WHERE payment_id = %s",
                                (self.key + "-new", self.key))
            run("retail")
            self.assertEqual(self.progress(), initial + 4)
            self.assertEqual(self.payment(), [(self.key + "-new", 375)])
            restored = replay.verify(self.warehouse, DATASETS["retail"])
            self.assertEqual(restored["verifiedRows"], {"payments": 6, "refunds": 1})
            self.assertEqual(restored["upperRevision"], initial + 4)
            with self.warehouse.transaction(force_rollback=True):
                self.warehouse.execute("DELETE FROM retail_ods_trade.payments WHERE order_id = %s", (self.key,))
                with self.assertRaisesRegex(InputRejected, "Restored rows differ"):
                    replay.verify(self.warehouse, DATASETS["retail"])
        finally:
            self.source.execute("DELETE FROM trade.payments WHERE order_id = %s", (self.key,))
            run("retail")
        self.assertEqual(self.payment(), [])
        self.assertEqual(self.progress(), initial + 5)
        self.assertEqual(self.active(), active)

    def test_gap_blocks_progress_until_resnapshot(self):
        initial, active = self.progress(), self.active()
        try:
            self.insert()
            # Remove only the synthetic change just created for this test.
            removed = self.source.execute("""
                DELETE FROM trade.changes WHERE row_key = %s AND revision = %s
            """, (self.key, initial + 1))
            self.assertEqual(removed.rowcount, 1)
            with self.assertRaises(InputRejected):
                run("retail")
            self.assertEqual(self.latest()[-1], "SOURCE_FEED_GAP")
            self.assertEqual(self.active(), active)
            self.assertEqual(self.progress(), initial)
            self.assertEqual(self.payment(), [])
        finally:
            self.source.execute("DELETE FROM trade.payments WHERE order_id = %s", (self.key,))
            run("retail", resnapshot=True)
        self.assertEqual(self.latest()[2:6], ("snapshot", 6, None, str(initial + 2)))
        self.assertEqual(self.active(), active)


if __name__ == "__main__":
    unittest.main(verbosity=2)
